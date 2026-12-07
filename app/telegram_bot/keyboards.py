"""Translate application actions to Telegram keyboards."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup


HOME = ReplyKeyboardMarkup([
    ['Ver carta', 'Realizar pedido'], ['Ver carrito', 'Consultar mis pedidos'],
    ['Cancelar pedido', 'Ayuda'],
], resize_keyboard=True, is_persistent=True)


def inline(buttons, layout=()):
    keys = [InlineKeyboardButton(label, callback_data=data) for label, data in buttons]
    rows, start = [], 0
    for size in layout:
        rows.append(keys[start:start + size])
        start += size
    return InlineKeyboardMarkup([row for row in rows if row] + [[key] for key in keys[start:]])
