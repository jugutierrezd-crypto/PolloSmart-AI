"""Bloque 2: seguimiento del pedido. SQLite temporal, sin Telegram ni proveedor de IA."""
import asyncio
import re
import sqlite3

import pytest

from app.database.sqlite import initialize
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.messages import STATUS_DETAILS

FLOW = ('EN_PROCESO', 'ENVIADO', 'COMPLETADO')


class Chat:
    def __init__(self, conversation, sender=123):
        self.conversation, self.sender, self.session = conversation, sender, {}

    def say(self, message):
        return asyncio.run(self.conversation.respond(self.sender, self.session, message=message))

    def tap(self, data):
        return asyncio.run(self.conversation.respond(self.sender, self.session, callback=data))

    def order(self, text='2 pollos enteros', payment='efectivo'):
        self.say(text)
        self.say('/finalizar')
        for value in ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'):
            self.say(value)
        summary = self.tap(f'payment:{payment}')
        reply = self.tap(next(d for _, d in summary.buttons if d.startswith('confirm:')))
        return int(re.search(r'#(\d+)', reply.text)[1]), reply


@pytest.fixture
def env(tmp_path):
    path = tmp_path / 'tracking.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    conversation = CustomerConversation(CustomerOrders(restaurant, 5000))
    return path, restaurant, lambda sender=123: Chat(conversation, sender)


def advance(restaurant, order_id, until):
    for status in FLOW[:FLOW.index(until) + 1]:
        restaurant.update_status(order_id, status, actor='administrador')


def outbox(path):
    with sqlite3.connect(path) as db:
        return db.execute('SELECT event_key FROM telegram_outbox ORDER BY id').fetchall()


def test_status_messages_are_distinct_for_every_state():
    assert set(STATUS_DETAILS) == {'BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO', 'CANCELADO'}
    assert len(set(STATUS_DETAILS.values())) == len(STATUS_DETAILS)


@pytest.mark.parametrize('status', ['EN_ESPERA', *FLOW])
def test_each_confirmed_state_has_its_own_message(env, status):
    _, restaurant, chat = env
    chat = chat()
    order_id, _ = chat.order()
    if status != 'EN_ESPERA':
        advance(restaurant, order_id, status)
    text = chat.say(f'/estado {order_id}').text
    assert STATUS_DETAILS[status] in text
    assert sum(detail in text for detail in STATUS_DETAILS.values()) == 1


def test_cancelled_state_message_hides_pending_payment(env):
    _, _, chat = env
    chat = chat()
    order_id, _ = chat.order()
    chat.say(f'/cancelar {order_id} me equivoqué')
    text = chat.say(f'/estado {order_id}').text
    assert '❌ Cancelado' in text and STATUS_DETAILS['CANCELADO'] in text and 'Pago:' not in text


def test_draft_state_message(env):
    _, _, chat = env
    chat = chat()
    chat.say('1 pollo entero')
    assert STATUS_DETAILS['BORRADOR'] in chat.say('/estado 1').text


@pytest.mark.parametrize('phrase', ['¿cómo va mi pedido?', 'como va mi pedido', '¿Dónde está mi pedido? 🛵',
                                    'cuando llega', '¿Ya viene?', 'seguimiento', 'estado', 'mi pedido',
                                    'COMO ANDA EL PEDIDO', 'qué pasó con mi pedido', 'rastrear mi pedido'])
def test_natural_phrases_show_latest_order(env, phrase):
    _, _, chat = env
    chat = chat()
    order_id, _ = chat.order()
    reply = chat.say(phrase)
    assert reply.text.startswith(f'Pedido #{order_id} · ⏳ En espera')
    assert ('🔄 Actualizar', f'status:{order_id}') in reply.buttons


def test_phrase_with_number_shows_that_order(env):
    _, _, chat = env
    chat = chat()
    first, _ = chat.order()
    chat.order('1 pollo entero')
    assert chat.say(f'¿cómo va mi pedido {first}?').text.startswith(f'Pedido #{first} ·')


def test_tracking_without_orders(env):
    _, _, chat = env
    reply = chat().say('¿cómo va mi pedido?')
    assert reply.text.startswith('Todavía no tenés pedidos confirmados')
    assert ('🍗 Ver carta', 'menu:0') in reply.buttons


def test_tracking_prefers_order_in_progress_over_finished(env):
    _, restaurant, chat = env
    chat = chat()
    active, _ = chat.order()
    finished, _ = chat.order('1 pollo entero')
    advance(restaurant, finished, 'COMPLETADO')
    assert chat.say('como va mi pedido').text.startswith(f'Pedido #{active} ·')


def test_tracking_falls_back_to_latest_finished_order(env):
    _, restaurant, chat = env
    chat = chat()
    order_id, _ = chat.order()
    advance(restaurant, order_id, 'COMPLETADO')
    assert chat.say('estado').text.startswith(f'Pedido #{order_id} · ✅ Entregado')


def test_several_orders_in_progress_offer_buttons(env):
    _, _, chat = env
    chat = chat()
    first, _ = chat.order()
    second, _ = chat.order('1 pollo entero')
    reply = chat.say('¿cómo va mi pedido?')
    assert reply.text.startswith(f'Pedido #{second} ·') and f'También tenés en curso: #{first}.' in reply.text
    assert (f'Estado #{first}', f'status:{first}') in reply.buttons


def test_someone_else_cannot_track_my_order(env):
    _, _, chat = env
    order_id, _ = chat().order()
    other = chat(456)
    assert other.say(f'como va mi pedido {order_id}').text == 'No encontré ese pedido entre tus pedidos.'
    assert other.say('como va mi pedido').text.startswith('Todavía no tenés pedidos')


@pytest.mark.parametrize('payment', ['efectivo', 'transferencia'])
def test_payment_pending_versus_received(env, payment):
    _, restaurant, chat = env
    chat = chat()
    order_id, _ = chat.order(payment=payment)
    assert f'Pago: {payment} · pendiente' in chat.say('estado').text
    restaurant.register_payment(order_id, payment, 40000)
    assert f'Pago: {payment} · recibido en parte' in chat.say('estado').text
    restaurant.register_payment(order_id, payment, 43000)
    assert f'Pago: {payment} · recibido' in chat.say('estado').text.replace('recibido en parte', '')


def test_confirmation_offers_status_button(env):
    _, _, chat = env
    chat = chat()
    order_id, reply = chat.order()
    assert ('📦 Ver estado', f'status:{order_id}') in reply.buttons
    assert chat.tap(f'status:{order_id}').text.startswith(f'Pedido #{order_id} · ⏳ En espera')


def test_refresh_button_shows_new_state(env):
    _, restaurant, chat = env
    chat = chat()
    order_id, _ = chat.order()
    restaurant.update_status(order_id, 'EN_PROCESO', actor='administrador')
    assert STATUS_DETAILS['EN_PROCESO'] in chat.tap(f'status:{order_id}').text


def test_checking_status_never_enqueues_notifications(env):
    path, restaurant, chat = env
    chat = chat()
    order_id, _ = chat.order()
    restaurant.update_status(order_id, 'EN_PROCESO', actor='administrador')
    before = outbox(path)
    for _ in range(3):
        chat.say('¿cómo va mi pedido?')
        chat.tap(f'status:{order_id}')
        chat.say(f'/estado {order_id}')
    assert outbox(path) == before == [(f'order:{order_id}:EN_PROCESO',)]


def test_repeated_transition_does_not_duplicate_notice(env):
    path, restaurant, chat = env
    order_id, _ = chat().order()
    restaurant.update_status(order_id, 'EN_PROCESO', actor='administrador')
    with pytest.raises(ValueError):
        restaurant.update_status(order_id, 'EN_PROCESO', actor='administrador')
    advance_rest = ('ENVIADO', 'COMPLETADO')
    for status in advance_rest:
        restaurant.update_status(order_id, status, actor='administrador')
    assert [key for (key,) in outbox(path)] == [f'order:{order_id}:{s}' for s in FLOW]


def test_tracking_phrase_during_checkout_is_not_saved_as_data(env):
    _, _, chat = env
    chat = chat()
    chat.say('1 pollo entero')
    chat.say('/finalizar')
    reply = chat.say('¿cómo va mi pedido?')
    assert reply.text.startswith('Todavía no tenés pedidos confirmados')  # Answered; the form continues.
    assert '↩️ Seguimos con tu compra.' in reply.text and chat.session['checkout']['fields'] == []


def test_cancellation_request_shown_in_tracking(env):
    _, restaurant, chat = env
    chat = chat()
    order_id, _ = chat.order()
    restaurant.update_status(order_id, 'EN_PROCESO', actor='administrador')
    chat.say(f'/cancelar {order_id} llegó tarde')
    text = chat.say('como va mi pedido').text
    assert STATUS_DETAILS['EN_PROCESO'] in text and 'Solicitud de cancelación pendiente.' in text


def test_product_phrases_still_add_to_cart(env):
    _, _, chat = env
    assert 'Pollo entero' in chat().say('quiero 1 pollo entero').text
