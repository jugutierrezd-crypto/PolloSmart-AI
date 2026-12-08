"""Spanish customer-facing formatting; amounts are already computed by the service."""
from dataclasses import dataclass

from app.order_states import STATE_NAMES


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: tuple[tuple[str, str], ...] = ()
    layout: tuple[int, ...] = ()  # Buttons per row; the rest go one per row.


HELP = ('ℹ️ Así podés usar el bot:\n'
        '• /menu: ver la carta\n'
        '• /carrito: revisar y finalizar tu pedido\n'
        '• /mispedidos: ver tus pedidos\n'
        '• /estado 12: consultar un pedido (o escribí «¿cómo va mi pedido?»)\n'
        '• /cancelar 12 motivo: cancelar un pedido\n\n'
        'También podés escribir «2 pollos enteros», «quitar medio pollo» o «cambiar a 3 arepas».')
PROMPTS = {
    'phone': '¿Cuál es tu número de teléfono?',
    'notes': '¿Querés agregar alguna observación? Escribí «sin observaciones» si no tenés ninguna.',
}
PAYMENT_NOTE = 'Tu pedido queda registrado; el pago se confirma cuando el restaurante lo reciba.'
PAYMENT_METHODS = {
    'efectivo': '💵 Efectivo: pagás al recibir.',
    'transferencia': '🏦 Transferencia: te damos los datos y enviás el comprobante.',
}
PROMPTS['payment'] = '💳 ¿Cómo querés pagar?\n' + '\n'.join(PAYMENT_METHODS.values()) + f'\n\n{PAYMENT_NOTE}'
TRANSFER_GENERIC = 'El restaurante te va a enviar los datos para transferir.'
RECEIPT_HINT = 'Cuando transfieras, mandá el comprobante por este chat (foto o PDF).'
ICONS = {'BORRADOR': '📝', 'EN_ESPERA': '⏳', 'EN_PROCESO': '👨‍🍳', 'ENVIADO': '🛵', 'COMPLETADO': '✅', 'CANCELADO': '❌'}
STATUS = {code: f'{ICONS[code]} {name}' for code, name in STATE_NAMES.items()}


def cop(value):
    return f"{value:,}".replace(',', '.') + ' COP'


def status_label(status):
    return STATUS.get(status, status)


def greeting(first_name, welcome):
    name = first_name.strip()[:40] if isinstance(first_name, str) else ''
    return f"¡Hola, {name}! {welcome}" if name else f'¡Hola! {welcome}'


def cart_text(cart):
    lines = [f"🛒 Tu carrito (#{cart['id']})"]
    lines.extend(f"• {i['quantity']} × {i['name'][:80]} ({cop(i['unit_price'])} c/u)" for i in cart['items'])
    lines.append('')
    lines.extend(f'{name}: {cop(cart[field])}' for name, field in (
        ('Subtotal', 'subtotal'), ('Domicilio', 'delivery_fee'), ('Descuento', 'discount'), ('Total', 'total'))
        if field != 'discount' or cart[field])
    return '\n'.join(lines)


def order_text(order):
    pending = '\nSolicitud de cancelación pendiente.' if order.get('cancellation_pending') else ''
    return f"Pedido #{order['id']} · {status_label(order['status'])} · {cop(order['total'])}{pending}"


def summary_text(cart, name, phone, address, notes, payment):
    lines = [f"📋 Revisá tu pedido #{cart['id']} antes de confirmar", '']
    lines.extend(f"• {i['quantity']} × {i['name'][:80]} ({cop(i['unit_price'])} c/u)" for i in cart['items'])
    lines += ['', f"Subtotal: {cop(cart['subtotal'])}", f"Domicilio: {cop(cart['delivery_fee'])}",
              f"Descuento: {cop(cart['discount'])}", f"💰 TOTAL A PAGAR: {cop(cart['total'])}", '',
              f'Nombre: {name}', f'Teléfono: {phone}', f'Dirección: {address}',
              f'Observaciones: {notes or "Sin observaciones"}', f'Pago: {PAYMENT_METHODS[payment]}', '',
              PAYMENT_NOTE, 'Confirmá solo si todo está bien.']
    return '\n'.join(lines)


STATUS_DETAILS = {
    'BORRADOR': 'Todavía no lo confirmaste. Abrí /carrito para finalizarlo.',
    'EN_ESPERA': 'Recibimos tu pedido. El restaurante lo va a aceptar en breve.',
    'EN_PROCESO': 'El restaurante aceptó tu pedido y lo está preparando.',
    'ENVIADO': 'Tu pedido salió y va camino a tu dirección.',
    'COMPLETADO': 'Tu pedido fue entregado. ¡Gracias por elegirnos!',
    'CANCELADO': 'Este pedido fue cancelado.',
}
PAYMENT_STATUS = {'PENDIENTE': 'pendiente', 'PARCIAL': 'recibido en parte', 'PAGADO': 'recibido',
                  'REEMBOLSO_PARCIAL': 'reembolsado en parte', 'REEMBOLSADO': 'reembolsado'}
PAYMENT_NAMES = {'efectivo': 'efectivo', 'transferencia': 'transferencia', 'MIXTO': 'efectivo y transferencia'}


def status_detail(order):
    """Full tracking message: state, what it means and payment, without repeating push notifications."""
    lines = [f"Pedido #{order['id']} · {status_label(order['status'])} · {cop(order['total'])}",
             STATUS_DETAILS.get(order['status'], '')]
    payment = PAYMENT_STATUS.get(order.get('payment_status'))
    if payment and not (order['status'] == 'CANCELADO' and order.get('payment_status') == 'PENDIENTE'):
        method = PAYMENT_NAMES.get(order.get('payment_method'))
        lines.append(f"Pago: {method} · {payment}" if method else f'Pago: {payment}')
    if order.get('cancellation_pending'):
        lines.append('Solicitud de cancelación pendiente.')
    return '\n'.join(line for line in lines if line)


def confirmation_text(order, transfer_info=None):
    lines = [f"✅ ¡Listo! Recibimos tu pedido #{order['id']}.",
             f"Estado: {status_label(order['status'])}. Te avisamos cuando cambie."]
    payment = order.get('payment_method')
    if payment == 'efectivo':
        lines.append(f"💵 Pagás {cop(order['total'])} en efectivo al recibir.")
    elif payment == 'transferencia':
        lines.append(f"🏦 Total a transferir: {cop(order['total'])}.")
        lines.append(f'Datos para transferir: {transfer_info}'
                     if transfer_info else TRANSFER_GENERIC)
        lines.append(RECEIPT_HINT)
    if payment in PAYMENT_METHODS:
        lines.append(PAYMENT_NOTE)
    return '\n'.join(lines)
