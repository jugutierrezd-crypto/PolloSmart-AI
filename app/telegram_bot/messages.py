"""Spanish customer-facing formatting; amounts are already computed by the service."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: tuple[tuple[str, str], ...] = ()


HELP = ('Usá /menu para ver la carta, /pedido para armar un pedido, /carrito para revisarlo, '
        '/mispedidos para ver tu historial, /estado ID para consultar un pedido y '
        '/cancelar ID MOTIVO para solicitar una cancelación. '
        'Ejemplos: «2 pollos enteros», «quitar medio pollo», «cambiar a 3 arepas».')
PROMPTS = {
    'phone': '¿Cuál es tu número de teléfono?',
    'notes': '¿Querés agregar alguna observación? Escribí «sin observaciones» si no tenés ninguna.',
    'payment': '¿Cómo preferís pagar? No se registrará ningún pago al confirmar.',
}


def cop(value):
    return f"{value:,}".replace(',', '.') + ' COP'


def cart_text(cart):
    lines = [f"Carrito #{cart['id']}"]
    lines.extend(f"• {i['quantity']} × {i['name'][:80]} ({cop(i['unit_price'])} c/u)" for i in cart['items'])
    lines.extend(f'{name}: {cop(cart[field])}' for name, field in (
        ('Subtotal', 'subtotal'), ('Domicilio', 'delivery_fee'), ('Descuento', 'discount'), ('Total', 'total')))
    return '\n'.join(lines)


def order_text(order):
    pending = '\nSolicitud de cancelación pendiente.' if order.get('cancellation_pending') else ''
    return f"Pedido #{order['id']} · {order['status']} · {cop(order['total'])}{pending}"
