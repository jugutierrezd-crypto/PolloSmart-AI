"""QA del bot: carrito y catálogo, mensajes fuera de flujo, aislamiento y cola de avisos (30 pruebas)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.database.sqlite import transaction
from app.services.catalog import Catalog
from app.services.notifications import enqueue_order_event
from app.telegram_bot.handlers import handle
from app.telegram_bot.outbox import deliver_pending

pytestmark = pytest.mark.qa
ADMIN = 'administrador'


# --- Carrito vacío, producto inexistente o agotado, precios (12) ---

def test_empty_cart_offers_menu_and_home(env):
    reply = env.chat().say('/carrito')
    assert reply.text.startswith('🛒 Tu carrito está vacío.')
    assert reply.buttons == (('🍗 Ver carta', 'menu:0'), ('🏠 Inicio', 'home:0'))


def test_remove_from_empty_cart_does_not_fail(env):
    assert env.chat().say('quitar pollo entero').text == 'No hay un carrito para editar.'


def test_unknown_product_is_explained(env):
    assert env.chat().say('2 hamburguesas').text.startswith('No pude identificar ese producto')


def test_ambiguous_product_asks_which_one(env):
    assert env.chat().say('1 pollo').text.startswith('¿A cuál producto te referís?')


def test_disabled_product_disappears_from_category(env):
    Catalog(env.path).update_product(1, available=False)
    assert 'Pollo entero' not in env.chat().tap('cat:0:0').text


def test_disabled_product_cannot_be_added_by_text(env):
    Catalog(env.path).update_product(1, available=False)
    assert 'Total' not in env.chat().say('2 pollos enteros').text


def test_cart_keeps_line_price_after_catalog_change(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    env.restaurant.update_product_prices(1, 45000, 23000)
    assert '(39.000 COP c/u)' in chat.say('/carrito').text


def test_quantity_edit_uses_current_catalog_price(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    env.restaurant.update_product_prices(1, 45000, 23000)
    assert '• 2 × Pollo entero (45.000 COP c/u)' in chat.tap('inc:1').text


def test_category_without_products_is_hidden(env):
    catalog = Catalog(env.path)
    for product in catalog.list_products():
        if product['category'] == 'Bebidas':
            catalog.update_product(product['id'], available=False)
    assert 'Bebidas' not in [label for label, _ in env.chat().say('/menu').buttons]


def test_menu_without_products_is_explained(env):
    catalog = Catalog(env.path)
    for product in catalog.list_products():
        catalog.update_product(product['id'], available=False)
    assert env.chat().say('/menu').text.startswith('Por ahora no hay productos disponibles')


def test_finish_with_empty_cart_is_explained(env):
    assert env.chat().say('/finalizar').text == 'No hay un carrito vigente con productos para confirmar.'


def test_checkout_button_for_other_cart_is_rejected(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    assert chat.tap('checkout:999').text == 'No hay un carrito vigente con productos para confirmar.'


# --- Fuera de flujo y aislamiento entre clientes (10) ---

@pytest.mark.parametrize('message', ['Contame del clima', '/comando_raro', 'gracias'])
def test_out_of_scope_messages_get_guidance(env, message):
    assert env.chat().say(message).text.startswith('Solo puedo ayudarte')


def test_plain_cancel_word_shows_cancellation_help(env):
    assert env.chat().say('cancelar').text.startswith('Para cancelar, indicá el número de pedido')


def test_plain_home_word_shows_home(env):
    assert env.chat().say('inicio').text == '🏠 ¿Qué querés hacer?'


def test_interleaved_customers_keep_separate_carts(env):
    ana, beto = env.chat(123), env.chat(456)
    ana.say('1 pollo entero')
    beto.say('2 porción de papas')
    assert 'Pollo entero' in ana.say('/carrito').text and 'papas' not in ana.say('/carrito').text
    assert 'papas' in beto.say('/carrito').text and 'Pollo entero' not in beto.say('/carrito').text


def test_other_customer_cannot_see_status(env):
    order_id = env.chat().order()
    assert env.chat(456).say(f'/estado {order_id}').text == 'No encontré ese pedido entre tus pedidos.'


def test_other_customer_cannot_use_status_button(env):
    order_id = env.chat().order()
    assert env.chat(456).tap(f'status:{order_id}').text == 'No encontré ese pedido entre tus pedidos.'


def update(text, *, chat_type='private', is_bot=False):
    reply_text = AsyncMock()
    return reply_text, SimpleNamespace(
        callback_query=None, effective_chat=SimpleNamespace(type=chat_type, id=1),
        effective_user=SimpleNamespace(id=123, is_bot=is_bot),
        effective_message=SimpleNamespace(text=text, reply_text=reply_text))


@pytest.mark.parametrize('kwargs', [{'chat_type': 'group'}, {'is_bot': True}])
def test_handler_ignores_groups_and_bots(env, kwargs):
    reply_text, event = update('/pedido', **kwargs)
    asyncio.run(handle(event, SimpleNamespace(bot_data={'conversation': env.conversation}, user_data={})))
    reply_text.assert_not_awaited()
    assert env.restaurant.list_orders() == []


# --- Cola de avisos (8) ---

def outbox(env):
    with transaction(env.path, write=False) as db:
        return [dict(row) for row in db.execute('SELECT * FROM telegram_outbox ORDER BY id')]


def test_status_change_enqueues_notice_for_customer(env):
    order_id = env.chat().order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    [event] = outbox(env)
    assert event['chat_id'] == 123 and event['message'].startswith(f'Pedido #{order_id} · 👨‍🍳')


def test_delivery_marks_sent_and_does_not_repeat(env):
    order_id = env.chat().order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    send = AsyncMock()
    asyncio.run(deliver_pending(env.path, send, now=lambda: 1000))
    asyncio.run(deliver_pending(env.path, send, now=lambda: 2000))
    assert send.await_count == 1 and outbox(env)[0]['sent_at'] == 1000


def test_failed_delivery_is_retried_later(env):
    order_id = env.chat().order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    asyncio.run(deliver_pending(env.path, AsyncMock(side_effect=RuntimeError()), now=lambda: 1000))
    event = outbox(env)[0]
    assert event['sent_at'] is None and event['next_attempt_at'] > 1000
    send = AsyncMock()
    asyncio.run(deliver_pending(env.path, send, now=lambda: event['next_attempt_at']))
    assert send.await_count == 1


def test_events_of_one_order_are_delivered_in_order(env):
    order_id = env.chat().order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    env.restaurant.update_status(order_id, 'ENVIADO', actor=ADMIN)
    asyncio.run(deliver_pending(env.path, AsyncMock(side_effect=RuntimeError()), now=lambda: 1000))
    send = AsyncMock()
    asyncio.run(deliver_pending(env.path, send, now=lambda: 1001))
    send.assert_not_awaited()  # The first event is still in backoff; the second must wait for it.


def test_same_event_is_not_enqueued_twice(env):
    order_id = env.chat().order()
    with transaction(env.path) as db:
        enqueue_order_event(db, order_id, 'EN_PROCESO')
        enqueue_order_event(db, order_id, 'EN_PROCESO')
    assert len(outbox(env)) == 1


def test_customer_cancellation_does_not_enqueue_notice(env):
    chat = env.chat()
    order_id = chat.order()
    chat.say(f'/cancelar {order_id} Motivo')
    assert outbox(env) == []


def test_request_resolutions_enqueue_notices(env):
    chat = env.chat()
    first, second = chat.order(), chat.order('1 cuarto de pollo')
    for order_id in (first, second):
        env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
        chat.say(f'/cancelar {order_id} Tarda mucho')
    env.restaurant.resolve_cancellation_request(first, approve=True)
    env.restaurant.resolve_cancellation_request(second, approve=False)
    events = {(e['order_id'], e['event']) for e in outbox(env)}
    assert {(first, 'APROBADA'), (second, 'RECHAZADA')} <= events


def test_delivery_batch_is_bounded(env):
    chat = env.chat()
    for _ in range(3):
        env.restaurant.update_status(chat.order('1 cuarto de pollo'), 'EN_PROCESO', actor=ADMIN)
    send = AsyncMock()
    asyncio.run(deliver_pending(env.path, send, now=lambda: 1000, limit=2))
    assert send.await_count == 2
