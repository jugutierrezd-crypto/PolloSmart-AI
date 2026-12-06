"""Persistent Telegram event creation inside the caller's write transaction."""

MESSAGES = {
    'EN_PROCESO': '¡Tu pedido ha sido aceptado! Estamos preparando tu comida.',
    'ENVIADO': '¡Tu pedido está en camino!',
    'COMPLETADO': 'Tu pedido ha sido completado. Gracias por elegir PolloSmart.',
    'CANCELADO': 'Tu pedido ha sido cancelado.',
    'APROBADA': 'Aprobamos tu solicitud de cancelación. Tu pedido ha sido cancelado.',
    'RECHAZADA': 'Tu solicitud de cancelación fue rechazada.',
}


def enqueue_order_event(db, order_id, event):
    db.execute('''INSERT INTO telegram_outbox (event_key, event, order_id, chat_id, message)
                  SELECT ?, ?, o.id, c.telegram_id, ? FROM orders o JOIN customers c ON c.id = o.customer_id
                  WHERE o.id = ? ON CONFLICT(event_key) DO NOTHING''',
               (f'order:{order_id}:{event}', event, f'Pedido #{order_id} · {MESSAGES[event]}', order_id))
