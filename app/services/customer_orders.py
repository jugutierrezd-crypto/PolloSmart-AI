"""Customer use cases. Ownership checks and writes share a transaction."""
import re
from uuid import uuid4

from app.database.sqlite import transaction

MAX_RECEIPTS = 5  # Per order: enough for retries, bounded against spam.
from app.services.restaurant import (
    append_product, confirm_draft, find, integer, order_rows, record_cancellation,
    record_status, text,
)


def owner(db, telegram_id, order_id):
    if type(order_id) is int and order_id > 2**63 - 1:  # Beyond SQLite: it cannot be one of their orders.
        raise ValueError('No encontré ese pedido entre tus pedidos.')
    row = db.execute('''SELECT o.* FROM orders o JOIN customers c ON c.id = o.customer_id
                        WHERE c.telegram_id = ? AND o.id = ?''', (telegram_id, integer(order_id, 1))).fetchone()
    if row is None:
        raise ValueError('No encontré ese pedido entre tus pedidos.')
    return row


def summary(db, order):
    items = order_rows(db, '''SELECT p.name, i.product_id, i.quantity, i.unit_price
                              FROM order_items i JOIN products p ON p.id = i.product_id
                              WHERE order_id = ? ORDER BY i.id''', order['id'])
    result = {k: order[k] for k in ('id', 'status', 'subtotal', 'delivery_fee', 'discount', 'payment_status',
                                    'payment_method')}
    result['total'] = max(0, result['subtotal'] + result['delivery_fee'] - result['discount'])
    result['items'] = items
    result['cancellation_pending'] = db.execute('''SELECT 1 FROM cancellation_requests
                                                    WHERE order_id = ? AND status = 'PENDIENTE'
                                                      AND rejected_at IS NULL''',
                                                 (order['id'],)).fetchone() is not None
    return result


def checkout_details(name, phone, address, notes, payment):
    name = text(name)
    if not 2 <= len(name) <= 100 or not all(c.isalpha() or c in " -'." for c in name) or not any(c.isalpha() for c in name):
        raise ValueError('Ingresá un nombre válido (de 2 a 100 caracteres).')
    phone = re.sub(r'[ ()-]', '', text(phone))
    if not re.fullmatch(r'\+?[0-9]{7,15}', phone):
        raise ValueError('Ingresá un teléfono con 7 a 15 dígitos.')
    address = text(address)
    if not 5 <= len(address) <= 200 or not any(c.isalnum() for c in address):
        raise ValueError('Ingresá una dirección válida (de 5 a 200 caracteres).')
    if not isinstance(notes, str) or len(notes) > 300:
        raise ValueError('Las observaciones pueden tener hasta 300 caracteres.')
    if payment not in ('efectivo', 'transferencia'):
        raise ValueError('Elegí efectivo o transferencia.')
    return name, phone, address, notes.strip(), payment


class CustomerOrders:
    def __init__(self, restaurant, delivery_fee):
        self.restaurant = restaurant
        self.delivery_fee = integer(delivery_fee)

    def products(self):
        return [{k: p[k] for k in ('id', 'name', 'description', 'category', 'price')}
                for p in self.restaurant.available_products()]

    def attach_receipt(self, telegram_id, file_id, unique_id, kind, order_id=None):
        """Link a Telegram file reference to the sender's order that still owes money.

        Picks the given order (if it is theirs and unpaid) or their latest unpaid one, preferring
        transfers. Returns None when there is no such order; never stores the image itself.
        """
        if kind not in ('foto', 'documento') or not all(
                isinstance(v, str) and 0 < len(v) <= 300 for v in (file_id, unique_id)):
            raise ValueError('No pude leer ese archivo. Probá enviarlo de nuevo como foto.')
        if order_id is not None and not 1 <= order_id <= 2**63 - 1:
            return None
        with transaction(self.restaurant.path) as db:
            order = db.execute('''SELECT o.id, o.total FROM orders o JOIN customers c ON c.id = o.customer_id
                                  WHERE c.telegram_id = ? AND o.status NOT IN ('BORRADOR', 'CANCELADO')
                                    AND o.payment_status IN ('PENDIENTE', 'PARCIAL') AND (? IS NULL OR o.id = ?)
                                  ORDER BY o.payment_method = 'transferencia' DESC, o.id DESC LIMIT 1''',
                               (telegram_id, order_id, order_id)).fetchone()
            if order is None:
                return None
            existing = db.execute('SELECT id FROM payment_receipts WHERE order_id = ? AND file_unique_id = ?',
                                  (order['id'], unique_id)).fetchone()
            if existing:
                return {'order_id': order['id'], 'total': order['total'], 'receipt_id': existing['id'], 'new': False}
            if db.execute('SELECT count(*) FROM payment_receipts WHERE order_id = ?',
                          (order['id'],)).fetchone()[0] >= MAX_RECEIPTS:
                raise ValueError(f"Ya recibimos {MAX_RECEIPTS} comprobantes para el pedido #{order['id']}. "
                                 'El restaurante los está revisando.')
            receipt = db.execute('''INSERT INTO payment_receipts (order_id, file_id, file_unique_id, kind)
                                    VALUES (?, ?, ?, ?)''', (order['id'], file_id, unique_id, kind)).lastrowid
            return {'order_id': order['id'], 'total': order['total'], 'receipt_id': receipt, 'new': True}

    def receipt_forwarded(self, receipt_id):
        with transaction(self.restaurant.path) as db:
            db.execute('UPDATE payment_receipts SET forwarded_at = CURRENT_TIMESTAMP WHERE id = ?',
                       (integer(receipt_id, 1),))

    def sold_out(self):
        """Products hidden from the menu, so the bot can explain instead of saying it does not know them."""
        with transaction(self.restaurant.path, write=False) as db:
            return [dict(row) for row in db.execute('SELECT id, name FROM products WHERE available = 0 ORDER BY id')]

    def draft(self, telegram_id, *, create=False):
        with transaction(self.restaurant.path, write=create) as db:
            row = db.execute('''SELECT o.* FROM orders o JOIN customers c ON c.id = o.customer_id
                                WHERE c.telegram_id = ? AND o.status = 'BORRADOR'
                                  AND o.request_key LIKE 'telegram:%' ORDER BY o.id DESC LIMIT 1''',
                             (telegram_id,)).fetchone()
            if row is None and create:
                db.execute("""INSERT INTO customers (telegram_id, name, phone, address) VALUES (?, '', '', '')
                              ON CONFLICT(telegram_id) DO NOTHING""", (telegram_id,))
                customer = find(db, 'SELECT id FROM customers WHERE telegram_id = ?', telegram_id)
                order_id = db.execute('''INSERT INTO orders (customer_id, request_key, address, delivery_fee, discount)
                                         VALUES (?, ?, '', ?, 0)''',
                                      (customer['id'], f'telegram:{uuid4().hex}', self.delivery_fee)).lastrowid
                record_status(db, order_id, None, 'BORRADOR', 'cliente')
                row = owner(db, telegram_id, order_id)
            return summary(db, row) if row else None

    def item(self, telegram_id, order_id, product_id, quantity, mode):
        product_id, quantity = integer(product_id, 1), integer(quantity)
        if mode not in ('add', 'set') or quantity > 99 or (mode == 'add' and not quantity):
            raise ValueError('Usá una cantidad entre 1 y 99 (o quitá el producto).')
        with transaction(self.restaurant.path) as db:
            order = owner(db, telegram_id, order_id)
            if order['status'] != 'BORRADOR':
                raise ValueError('Solo podés editar un borrador.')
            rows = list(db.execute('SELECT * FROM order_items WHERE order_id = ? AND product_id = ?',
                                   (order_id, product_id)))
            existing = sum(row['quantity'] for row in rows)
            if mode == 'add':
                if existing + quantity > 99:
                    raise ValueError('Se permiten hasta 99 unidades por producto.')
                if not existing and len(summary(db, order)['items']) >= 20:
                    raise ValueError('El carrito admite hasta 20 líneas de productos.')
                product = find(db, 'SELECT * FROM products WHERE id = ? AND available = 1', product_id)
                if rows and all(row['unit_price'] == product['price'] and row['unit_cost'] == product['cost']
                                and row['chicken_quarters'] == row['quantity'] * product['chicken_quarters']
                                for row in rows):
                    # Consolidate with a new snapshot after checking availability.
                    quantity += existing
                    mode = 'set'
                elif len(summary(db, order)['items']) >= 20:
                    raise ValueError('El carrito admite hasta 20 líneas de productos.')
            if mode == 'set':
                if not rows:
                    raise ValueError('Ese producto no está en tu carrito.')
                db.execute('DELETE FROM order_items WHERE order_id = ? AND product_id = ?', (order_id, product_id))
                subtotal = order['subtotal'] - sum(row['subtotal'] for row in rows)
                db.execute('UPDATE orders SET subtotal = ? WHERE id = ?', (subtotal, order_id))
                order = owner(db, telegram_id, order_id)
            if quantity:
                append_product(db, order, product_id, quantity)
            return summary(db, owner(db, telegram_id, order_id))

    def confirm(self, telegram_id, order_id, key, expected, details):
        if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{32}', key):
            raise ValueError('Confirmación inválida.')
        with transaction(self.restaurant.path) as db:
            order = owner(db, telegram_id, order_id)
            if order['checkout_key'] == key:
                return summary(db, order)
            if order['status'] != 'BORRADOR' or details is None or summary(db, order) != expected:
                raise ValueError('El resumen venció o cambió. Revisá el carrito y finalizá de nuevo.')
            name, phone, address, notes, payment = checkout_details(*details)
            if db.execute('''SELECT 1 FROM order_items i JOIN products p ON p.id = i.product_id
                             WHERE i.order_id = ? AND p.available = 0 LIMIT 1''', (order_id,)).fetchone():
                raise ValueError('Hay un producto no disponible. Quitalo del carrito y revisá el resumen.')
            db.execute('UPDATE customers SET name = ?, phone = ?, address = ? WHERE id = ?',
                       (name, phone, address, order['customer_id']))
            db.execute('''UPDATE orders SET address = ?, notes = ?, payment_method = ?, checkout_key = ?,
                          customer_name = ?, customer_phone = ? WHERE id = ?''',
                       (address, notes, payment, key, name, phone, order_id))
            confirm_draft(db, order, 'cliente')
            return summary(db, owner(db, telegram_id, order_id))

    def orders(self, telegram_id, *, before=None):
        with transaction(self.restaurant.path, write=False) as db:
            return [dict(row) for row in db.execute('''SELECT o.id, o.status, o.total FROM orders o
                    JOIN customers c ON c.id = o.customer_id WHERE c.telegram_id = ?
                    AND o.status <> 'BORRADOR' AND (? IS NULL OR o.id < ?)
                    AND NOT EXISTS (SELECT 1 FROM order_history h WHERE h.order_id = o.id
                                      AND h.old_status = 'BORRADOR' AND h.new_status = 'CANCELADO')
                    ORDER BY o.id DESC LIMIT 10''', (telegram_id, before, before))]

    def status(self, telegram_id, order_id):
        with transaction(self.restaurant.path, write=False) as db:
            return summary(db, owner(db, telegram_id, order_id))

    def cancel(self, telegram_id, order_id, reason, *, draft_only=False):
        with transaction(self.restaurant.path) as db:
            order = owner(db, telegram_id, order_id)
            reason = text(reason)
            if len(reason) > 300:
                raise ValueError('El motivo puede tener hasta 300 caracteres.')
            status = order['status']
            if draft_only and status != 'BORRADOR':
                raise ValueError('Ese borrador ya no está vigente.')
            if status in ('BORRADOR', 'EN_ESPERA'):
                record_cancellation(db, order, reason, 'cliente')
                return 'Pedido cancelado.' if status == 'EN_ESPERA' else 'Borrador descartado.'
            if status == 'ENVIADO':
                raise ValueError('Tu pedido ya fue enviado y no se puede cancelar desde el bot. Comunicate con el restaurante.')
            if status == 'EN_PROCESO':
                existing = db.execute('SELECT reason, rejected_at FROM cancellation_requests WHERE order_id = ?',
                                      (order_id,)).fetchone()
                if existing and existing['rejected_at'] is not None:
                    return 'La solicitud de cancelación fue rechazada.'
                if existing and existing['reason'] != reason:
                    raise ValueError('Ya hay una solicitud registrada con otro motivo.')
                if not existing:
                    db.execute('''INSERT INTO cancellation_requests (order_id, customer_id, reason)
                                  VALUES (?, ?, ?)''', (order_id, order['customer_id'], reason))
                return 'Solicitud registrada. El restaurante debe aprobarla.'
            raise ValueError('Ese pedido no se puede cancelar directamente.')
