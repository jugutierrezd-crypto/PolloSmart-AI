"""Spanish customer-facing formatting; amounts are already computed by the service."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: tuple[tuple[str, str], ...] = ()
    layout: tuple[int, ...] = ()  # Buttons per row; the rest go one per row.


HELP = ('ℹ️ Así podés usar el bot:\n'
        '• /menu: ver la carta\n'
        '• /carrito: revisar y finalizar tu pedido\n'
        '• /mispedidos: ver tus pedidos\n'
        '• /estado 12: consultar un pedido\n'
        '• /cancelar 12 motivo: cancelar un pedido\n\n'
        'También podés escribir «2 pollos enteros», «quitar medio pollo» o «cambiar a 3 arepas».')
PROMPTS = {
    'phone': '¿Cuál es tu número de teléfono?',
    'notes': '¿Querés agregar alguna observación? Escribí «sin observaciones» si no tenés ninguna.',
    'payment': '¿Cómo preferís pagar? No se registrará ningún pago al confirmar.',
}
STATUS = {
    'BORRADOR': '📝 Sin confirmar',
    'EN_ESPERA': '⏳ En espera',
    'EN_PROCESO': '👨‍🍳 En preparación',
    'ENVIADO': '🛵 En camino',
    'COMPLETADO': '✅ Entregado',
    'CANCELADO': '❌ Cancelado',
}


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


def confirmation_text(order_id, status):
    return (f"✅ ¡Listo! Recibimos tu pedido #{order_id}.\n"
            f"Estado: {status_label(status)}. Te avisamos cuando cambie.")
