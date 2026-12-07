"""Persistent Telegram event creation inside the caller's write transaction."""

MESSAGES = {
    'EN_PROCESO': '👨‍🍳 ¡Aceptamos tu pedido! Ya lo estamos preparando.',
    'ENVIADO': '🛵 ¡Tu pedido está en camino!',
    'COMPLETADO': '✅ Pedido entregado. ¡Gracias por elegir PolloSmart!',
    'CANCELADO': '❌ Cancelamos tu pedido.',
    'APROBADA': '❌ Aprobamos tu solicitud: cancelamos tu pedido.',
    'RECHAZADA': 'No pudimos aprobar tu solicitud de cancelación. Tu pedido sigue en curso.',
}


def enqueue_order_event(db, order_id, event):
    db.execute('''INSERT INTO telegram_outbox (event_key, event, order_id, chat_id, message)
                  SELECT ?, ?, o.id, c.telegram_id, ? FROM orders o JOIN customers c ON c.id = o.customer_id
                  WHERE o.id = ? ON CONFLICT(event_key) DO NOTHING''',
               (f'order:{order_id}:{event}', event, f'Pedido #{order_id} · {MESSAGES[event]}', order_id))
