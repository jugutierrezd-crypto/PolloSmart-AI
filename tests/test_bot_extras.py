"""Nombre de producto solo, estado en medio de la compra y fotos/archivos (SQLite temporal, Telegram simulado)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.ext import MessageHandler

from app.database.sqlite import initialize
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.handlers import ATTACHMENT_REPLY, handle_attachment


@pytest.fixture
def env(tmp_path):
    path = tmp_path / 'extras.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    conversation = CustomerConversation(CustomerOrders(restaurant, 5000))

    class Chat:
        def __init__(self, sender=123):
            self.sender, self.session = sender, {}

        def say(self, message):
            return asyncio.run(conversation.respond(self.sender, self.session, message=message))

        def tap(self, data):
            return asyncio.run(conversation.respond(self.sender, self.session, callback=data))

        def cart(self):
            cart = conversation.orders.draft(self.sender)
            return {i['name']: i['quantity'] for i in cart['items']} if cart else {}

        def to_step(self, answers):
            self.say('1 pollo entero')
            self.say('/finalizar')
            for value in answers:
                self.say(value)

        def order(self):
            self.to_step(('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'))
            summary = self.tap('payment:efectivo')
            self.tap(next(d for _, d in summary.buttons if d.startswith('confirm:')))

    return SimpleNamespace(path=path, restaurant=restaurant, conversation=conversation, chat=Chat)


# --- Solo el nombre del producto ---------------------------------------------------------------------------

@pytest.mark.parametrize('text, name', [('pollo entero', 'Pollo entero'), ('Pollo Entero 🍗', 'Pollo entero'),
                                        ('medio pollo', 'Medio pollo'), ('papas', 'Porción de papas'),
                                        ('Gaseosa personal!', 'Gaseosa personal')])
def test_bare_product_name_adds_one(env, text, name):
    chat = env.chat()
    reply = chat.say(text)
    assert chat.cart() == {name: 1} and name in reply.text


def test_bare_name_twice_adds_two(env):
    chat = env.chat()
    chat.say('pollo entero')
    chat.say('pollo entero')
    assert chat.cart() == {'Pollo entero': 2}


def test_ambiguous_bare_name_asks_which(env):
    chat = env.chat()
    assert chat.say('pollo').text.startswith('¿A cuál producto te referís?')
    assert chat.cart() == {}


def test_bare_name_of_sold_out_product_is_explained(env):
    product = next(p for p in Catalog(env.path).list_products() if p['name'] == 'Pollo entero')
    Catalog(env.path).update_product(product['id'], available=False)
    chat = env.chat()
    assert chat.say('pollo entero').text.startswith('😔 Por ahora se nos agotó Pollo entero')
    assert chat.cart() == {}


@pytest.mark.parametrize('text', ['buenas tardes', 'gracias', 'hamburguesa', 'de'])
def test_non_product_words_are_not_added(env, text):
    chat = env.chat()
    chat.say(text)
    assert chat.cart() == {}


# --- Estado en medio de la compra ----------------------------------------------------------------------------

def test_status_question_at_name_step_answers_and_continues(env):
    chat = env.chat()
    chat.order()
    chat.to_step(())
    reply = chat.say('¿cómo va mi pedido?')
    assert reply.text.startswith('Pedido #1 · ⏳ En espera')
    assert '↩️ Seguimos con tu compra.' in reply.text and '¿A nombre de quién' in reply.text
    assert chat.session['checkout']['fields'] == []
    chat.say('Beto')
    assert chat.session['checkout']['fields'] == ['Beto']


def test_status_question_at_payment_step_keeps_payment_buttons(env):
    chat = env.chat()
    chat.order()
    chat.to_step(('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'))
    reply = chat.say('estado')
    assert ('💵 Pagar en efectivo', 'payment:efectivo') in reply.buttons
    assert 'TOTAL A PAGAR' in chat.tap('payment:efectivo').text


def test_status_question_at_summary_keeps_confirmation_working(env):
    chat = env.chat()
    chat.order()
    chat.to_step(('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'))
    chat.tap('payment:efectivo')
    reply = chat.say('¿dónde está mi pedido?')
    assert 'TOTAL A PAGAR' in reply.text
    confirm = next(d for _, d in reply.buttons if d.startswith('confirm:'))
    assert chat.tap(confirm).text.startswith('✅ ¡Listo! Recibimos tu pedido #2.')


def test_status_question_with_number_during_checkout(env):
    chat = env.chat()
    chat.order()
    chat.to_step(('Ana',))
    reply = chat.say('como va mi pedido 1')
    assert reply.text.startswith('Pedido #1 ·') and 'teléfono' in reply.text


def test_status_question_while_changing_payment(env):
    chat = env.chat()
    chat.to_step(('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'))
    chat.tap('payment:efectivo')
    chat.tap('repay:0')
    reply = chat.say('seguimiento')
    assert reply.buttons[-1] == ('↩️ Volver al resumen', 'review:0')


def test_other_customer_order_number_during_checkout_is_private(env):
    env.chat(1).order()
    chat = env.chat(2)
    chat.to_step(())
    assert chat.say('como va mi pedido 1').text == 'No encontré ese pedido entre tus pedidos.'
    assert 'checkout' in chat.session


# --- Fotos y archivos ----------------------------------------------------------------------------------------

def update(chat_type='private', is_bot=False):
    reply_text = AsyncMock()
    return SimpleNamespace(effective_chat=SimpleNamespace(type=chat_type, id=5),
                           effective_user=SimpleNamespace(id=5, is_bot=is_bot),
                           effective_message=SimpleNamespace(text=None, reply_text=reply_text)), reply_text


def test_photo_in_private_chat_gets_explanation():
    event, reply_text = update()
    asyncio.run(handle_attachment(event, SimpleNamespace()))
    assert reply_text.await_args.args[0] == ATTACHMENT_REPLY and 'comprobante' in ATTACHMENT_REPLY


@pytest.mark.parametrize('chat_type, is_bot', [('group', False), ('supergroup', False), ('private', True)])
def test_photo_outside_private_or_from_bot_is_ignored(chat_type, is_bot):
    event, reply_text = update(chat_type, is_bot)
    asyncio.run(handle_attachment(event, SimpleNamespace()))
    reply_text.assert_not_awaited()


def test_application_routes_photos_and_documents(env):
    from app.telegram_bot.main import build_application
    app = build_application('123456:placeholder', env.path)
    handlers = [h for group in app.handlers.values() for h in group if isinstance(h, MessageHandler)]
    attachment = next(h for h in handlers if h.callback is handle_attachment)
    photo = SimpleNamespace(photo=[object()], document=None, text=None)
    assert attachment.filters.check_update(SimpleNamespace(effective_message=photo, message=photo,
                                                           edited_message=None, channel_post=None,
                                                           edited_channel_post=None)) is not False
