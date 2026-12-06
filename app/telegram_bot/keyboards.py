"""Translate application actions to Telegram keyboards."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup


HOME = ReplyKeyboardMarkup([
    ['Ver carta', 'Realizar pedido'], ['Ver carrito', 'Consultar mis pedidos'],
    ['Cancelar pedido', 'Ayuda'],
], resize_keyboard=True, is_persistent=True)


def inline(buttons):
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data)] for label, data in buttons])
