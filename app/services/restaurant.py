"""Transactional domain services for trusted application callers."""
from datetime import date
from pathlib import Path

from app.database.sqlite import transaction
from app.services.notifications import enqueue_order_event

NEXT_STATUS = {'EN_ESPERA': 'EN_PROCESO', 'EN_PROCESO': 'ENVIADO', 'ENVIADO': 'COMPLETADO'}


def integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ValueError(f'Expected an integer between {minimum} and the SQLite integer limit')
    return value


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Expected non-empty text')
    return value.strip()


def find(db, sql, value):
    row = db.execute(sql, (value,)).fetchone()
    if row is None:
        raise ValueError('Record not found')
    return row


def order_row(db, order_id):
    return find(db, 'SELECT * FROM orders WHERE id = ?', order_id)


def order_rows(db, query, order_id):
    return [dict(row) for row in db.execute(query, (order_id,))]


def record_status(db, order_id, previous, status, actor):
    db.execute('INSERT INTO order_history (order_id, old_status, new_status, actor) VALUES (?, ?, ?, ?)',
               (order_id, previous, status, actor))


def change_status(db, order, status, actor):
    db.execute('UPDATE orders SET status = ? WHERE id = ?', (status, order['id']))
    record_status(db, order['id'], order['status'], status, text(actor))


def received_amount(db, order_id):
    return db.execute("SELECT coalesce(sum(amount), 0) FROM payments WHERE order_id = ? AND status = 'RECIBIDO'",
                      (order_id,)).fetchone()[0]


def append_product(db, order, product_id, quantity):
    order_id = order['id']
    product = find(db, 'SELECT * FROM products WHERE id = ? AND available = 1', product_id)
    quantity = integer(quantity, 1)
    subtotal = integer(order['subtotal'] + quantity * product['price'])
    integer(subtotal + order['delivery_fee'])
    db.execute('''INSERT INTO order_items (order_id, product_id, quantity, unit_price, unit_cost, chicken_quarters)
               VALUES (?, ?, ?, ?, ?, ?)''', (order_id, product_id, quantity, product['price'],
                                            product['cost'], integer(quantity * product['chicken_quarters'])))
    db.execute('UPDATE orders SET subtotal = ? WHERE id = ?', (subtotal, order_id))


def confirm_draft(db, order, actor):
    if order['status'] != 'BORRADOR':
        raise ValueError('Only drafts can be confirmed')
    if not db.execute('SELECT 1 FROM order_items WHERE order_id = ? LIMIT 1', (order['id'],)).fetchone():
        raise ValueError('Cannot confirm an empty order')
    if order['discount'] > order['subtotal'] + order['delivery_fee']:
        raise ValueError('Discount exceeds subtotal plus delivery fee')
    change_status(db, order, 'EN_ESPERA', actor)


def record_cancellation(db, order, reason, actor, incurred_cost=0, refunded=0):
    order_id = order['id']
    refunded = integer(refunded)
    received = received_amount(db, order_id)
    if refunded > received:
        raise ValueError('Refund exceeds payments received')
    db.execute('''INSERT INTO cancellations (order_id, reason, actor, order_value, incurred_cost, refunded)
               VALUES (?, ?, ?, ?, ?, ?)''',
               (order_id, text(reason), actor, (0 if order['status'] == 'BORRADOR' else order['total']), integer(incurred_cost), refunded))
    if refunded:
        payment_status = 'REEMBOLSADO' if refunded == received else 'REEMBOLSO_PARCIAL'
        db.execute('UPDATE orders SET payment_status = ? WHERE id = ?', (payment_status, order_id))
    change_status(db, order, 'CANCELADO', actor)
    if actor == 'administrador':
        approved = db.execute("""UPDATE cancellation_requests
                      SET status = 'APROBADA', resolved_at = CURRENT_TIMESTAMP, resolved_by = ?
                      WHERE order_id = ? AND status = 'PENDIENTE' AND rejected_at IS NULL""", (actor, order_id))
        enqueue_order_event(db, order_id, 'APROBADA' if approved.rowcount else 'CANCELADO')


def can_admin_cancel(order):
    return order['status'] in ('EN_ESPERA', 'EN_PROCESO')


class Restaurant:
    def __init__(self, path):
        self.path = Path(path)

    def register_customer(self, name, telegram_id, phone, address):
        with transaction(self.path) as db:
            return db.execute('INSERT INTO customers (name, telegram_id, phone, address) VALUES (?, ?, ?, ?)',
                              (text(name), integer(telegram_id, 1), text(phone), text(address))).lastrowid

    def available_products(self):
        with transaction(self.path, write=False) as db:
            return [dict(row) for row in db.execute('SELECT * FROM products WHERE available = 1 ORDER BY id')]

    def update_product_prices(self, product_id, price, cost):
        with transaction(self.path) as db:
            result = db.execute('UPDATE products SET price = ?, cost = ? WHERE id = ?',
                                (integer(price), integer(cost), product_id))
            if not result.rowcount:
                raise ValueError('Product not found')

    def create_order(self, customer_id, address, request_key, *, delivery_fee=0, discount=0, notes=''):
        """Reuse the same request key for retries; a new purchase needs a new key."""
        key = text(request_key)
        payload = (text(address), integer(delivery_fee), integer(discount), notes.strip())
        with transaction(self.path) as db:
            existing = db.execute('SELECT * FROM orders WHERE customer_id = ? AND request_key = ?',
                                  (customer_id, key)).fetchone()
            if existing:
                if payload != tuple(existing[field] for field in ('address', 'delivery_fee', 'discount', 'notes')):
                    raise ValueError('Request key already used with different order data')
                return existing['id']
            cursor = db.execute('''INSERT INTO orders (customer_id, request_key, address, delivery_fee, discount, notes)
                                VALUES (?, ?, ?, ?, ?, ?)''', (customer_id, key, *payload))
            record_status(db, cursor.lastrowid, None, 'BORRADOR', 'sistema')
            return cursor.lastrowid

    def add_product(self, order_id, product_id, quantity):
        with transaction(self.path) as db:
            order = order_row(db, order_id)
            if order['status'] != 'BORRADOR':
                raise ValueError('Only orders awaiting confirmation are editable')
            append_product(db, order, product_id, quantity)

    def get_order(self, order_id):
        with transaction(self.path, write=False) as db:
            order = dict(order_row(db, order_id))
            order['items'] = order_rows(db, 'SELECT * FROM order_items WHERE order_id = ? ORDER BY id', order_id)
            order['payments'] = order_rows(db, 'SELECT * FROM payments WHERE order_id = ? ORDER BY id', order_id)
            cancellation = db.execute('SELECT * FROM cancellations WHERE order_id = ?', (order_id,)).fetchone()
            order['cancellation'] = dict(cancellation) if cancellation else None
            request = db.execute('SELECT * FROM cancellation_requests WHERE order_id = ?', (order_id,)).fetchone()
            order['cancellation_request'] = dict(request) if request else None
            if request and request['rejected_at'] is not None:
                order['cancellation_request'].update(status='RECHAZADA', resolved_at=request['rejected_at'],
                                                     resolved_by=request['rejected_by'])
            return order

    def confirm_order(self, order_id, *, actor='sistema'):
        with transaction(self.path) as db:
            confirm_draft(db, order_row(db, order_id), actor)

    def update_status(self, order_id, status, *, actor='sistema'):
        """Trusted application boundary; never expose this method to customers."""
        with transaction(self.path) as db:
            order = order_row(db, order_id)
            if actor != 'administrador' or status is None or NEXT_STATUS.get(order['status']) != status:
                raise ValueError('Invalid or unauthorized order transition')
            change_status(db, order, status, actor)
            enqueue_order_event(db, order_id, status)

    def list_orders(self, *, status=None, payment_status=None, cancellation_pending=False, before=None, limit=50):
        """List newest first, including drafts unless a status filter is supplied."""
        before = integer(before, 1) if before is not None else None
        limit = integer(limit, 1)
        with transaction(self.path, write=False) as db:
            return [dict(row) for row in db.execute('''SELECT o.* FROM orders o
                WHERE (? IS NULL OR o.status = ?) AND (? IS NULL OR o.payment_status = ?)
                  AND (? IS NULL OR o.id < ?)
                  AND (NOT ? OR EXISTS (SELECT 1 FROM cancellation_requests r WHERE r.order_id = o.id
                                       AND r.status = 'PENDIENTE' AND r.rejected_at IS NULL))
                ORDER BY o.id DESC LIMIT ?''',
                (status, status, payment_status, payment_status, before, before, cancellation_pending, limit))]

    def current_orders(self):
        with transaction(self.path, write=False) as db:
            return [dict(row) for row in db.execute('''SELECT * FROM orders
                    WHERE status IN ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO') ORDER BY id''')]

    def history(self, order_id):
        with transaction(self.path, write=False) as db:
            order_row(db, order_id)
            return order_rows(db, 'SELECT * FROM order_history WHERE order_id = ? ORDER BY id', order_id)

    def cancel_order(self, order_id, reason, actor, *, customer_id=None, incurred_cost=0, refunded=0):
        """Record cancellation and any refund already issued; do not move money."""
        with transaction(self.path) as db:
            order = order_row(db, order_id)
            waiting = order['status'] == 'EN_ESPERA'
            if actor == 'cliente':
                permitted = (waiting or order['status'] == 'BORRADOR') and customer_id == order['customer_id'] and incurred_cost == refunded == 0
            else:
                permitted = actor == 'administrador' and can_admin_cancel(order)
            if not permitted:
                raise ValueError('Cancellation not authorized; sent orders require separate handling')
            record_cancellation(db, order, reason, actor, incurred_cost, refunded)

    def resolve_cancellation_request(self, order_id, *, approve, incurred_cost=0, refunded=0, reason=None):
        """Resolve one pending request as administrator without moving money."""
        if type(approve) is not bool or (not approve and (incurred_cost or refunded or reason is not None)):
            raise ValueError('Invalid cancellation resolution')
        with transaction(self.path) as db:
            order = order_row(db, order_id)
            request = db.execute("""SELECT reason FROM cancellation_requests WHERE order_id = ?
                                    AND status = 'PENDIENTE' AND rejected_at IS NULL""", (order_id,)).fetchone()
            if request is None:
                raise ValueError('No pending cancellation request')
            if approve:
                if not can_admin_cancel(order):
                    raise ValueError('Cancellation not authorized; sent orders require separate handling')
                record_cancellation(db, order, request['reason'] if reason is None else text(reason),
                                    'administrador', incurred_cost, refunded)
            else:
                db.execute("""UPDATE cancellation_requests SET rejected_at = CURRENT_TIMESTAMP,
                              rejected_by = 'administrador' WHERE order_id = ?""", (order_id,))
                enqueue_order_event(db, order_id, 'RECHAZADA')

    def register_expense(self, expense_date, category, description, amount):
        with transaction(self.path) as db:
            return db.execute('INSERT INTO expenses (date, category, description, amount) VALUES (?, ?, ?, ?)',
                              (date.fromisoformat(expense_date).isoformat(), text(category), text(description),
                               integer(amount, 1))).lastrowid

    def get_expense(self, expense_id):
        with transaction(self.path, write=False) as db:
            return dict(find(db, 'SELECT * FROM expenses WHERE id = ?', expense_id))

    def register_payment(self, order_id, method, amount, *, status='RECIBIDO'):
        """Record an external payment event; only received records affect the order balance."""
        amount = integer(amount, 1)
        method = text(method)
        if status not in ('RECIBIDO', 'PENDIENTE', 'RECHAZADO'):
            raise ValueError('Invalid payment status')
        with transaction(self.path) as db:
            order = order_row(db, order_id)
            if order['status'] in ('BORRADOR', 'CANCELADO'):
                raise ValueError('Payment requires a confirmed, non-cancelled order')
            if status == 'RECIBIDO':
                paid = received_amount(db, order_id) + amount
                if paid > order['total']:
                    raise ValueError('Payment exceeds outstanding balance')
                previous_method = order['payment_method']
                summary_method = method if not received_amount(db, order_id) or previous_method == method else 'MIXTO'
                summary_status = 'PAGADO' if paid == order['total'] else 'PARCIAL'
                db.execute('UPDATE orders SET payment_status = ?, payment_method = ? WHERE id = ?',
                           (summary_status, summary_method, order_id))
            return db.execute('INSERT INTO payments (order_id, method, amount, status) VALUES (?, ?, ?, ?)',
                              (order_id, method, amount, status)).lastrowid
