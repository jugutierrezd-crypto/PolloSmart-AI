"""QA de integración bot ↔ panel por la misma base, los servicios y la cola de avisos (12 pruebas)."""
from datetime import datetime, timedelta

import pytest

from app.database.sqlite import transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from dashboard.order_queries import BOGOTA, active_order_count, attention_orders, order_page

pytestmark = pytest.mark.qa
ADMIN = 'administrador'


def today():
    return datetime.now(BOGOTA).date()


def panel_rows(env, statuses, **options):
    return order_page(env.path, today(), today(), statuses=statuses, **options)[0]


def outbox(env):
    with transaction(env.path, write=False) as db:
        return [dict(row) for row in db.execute('SELECT * FROM telegram_outbox ORDER BY id')]


def test_bot_order_appears_in_orders_view(env, panel):
    order_id = env.chat().order(name='Cliente Ficticio')
    app = panel('Pedidos')
    assert not app.exception
    assert any(button.key == f'open-{order_id}' for button in app.button)
    [row] = panel_rows(env, ('EN_ESPERA',))
    assert row['display_name'] == 'Cliente Ficticio' and row['items'][0]['product_name'] == 'Pollo entero'


def test_panel_status_change_is_visible_in_bot(env):
    chat = env.chat()
    order_id = chat.order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    assert '👨‍🍳 En preparación' in chat.say(f'/estado {order_id}').text


def test_panel_status_change_notifies_the_right_chat(env):
    order_id = env.chat(777).order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    [event] = outbox(env)
    assert (event['chat_id'], event['event']) == (777, 'EN_PROCESO')


def test_product_disabled_in_panel_disappears_from_bot(env):
    Catalog(env.path).update_product(4, available=False)
    assert 'Combo familiar' not in env.chat().tap('cat:1:0').text


def test_price_change_in_panel_reaches_bot(env):
    Catalog(env.path).update_product(1, price=41000)
    chat = env.chat()
    assert 'Pollo entero: 41.000 COP' in chat.tap('cat:0:0').text
    assert 'Total: 46.000 COP' in chat.tap('add:1:1').text


def test_product_created_in_panel_appears_in_bot(env):
    Catalog(env.path).create_product(sku='qa-limonada', name='Limonada natural', description='Vaso',
                                     category='Bebidas', price=6000, cost=2000, chicken_quarters=0)
    assert 'Limonada natural: 6.000 COP' in env.chat().tap('cat:3:0').text


def test_customer_cancellation_is_visible_in_panel(env):
    chat = env.chat()
    order_id = chat.order()
    chat.say(f'/cancelar {order_id} Cambié de planes')
    [row] = panel_rows(env, ('CANCELADO',))
    assert (row['id'], row['cancellation_actor'], row['cancellation_reason']) == (order_id, 'cliente', 'Cambié de planes')
    assert active_order_count(env.path) == 0


def test_customer_request_reaches_panel_attention(env):
    chat = env.chat()
    order_id = chat.order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    chat.say(f'/cancelar {order_id} Tarda mucho')
    assert [row['id'] for row in panel_rows(env, ('EN_PROCESO',), pending_only=True)] == [order_id]
    rows, _ = attention_orders(env.path, datetime.now(BOGOTA), 60)
    assert rows[0]['id'] == order_id and rows[0]['pending']


def test_panel_approval_reaches_bot_and_queue(env):
    chat = env.chat()
    order_id = chat.order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    chat.say(f'/cancelar {order_id} Tarda mucho')
    env.restaurant.resolve_cancellation_request(order_id, approve=True)
    assert '❌ Cancelado' in chat.say(f'/estado {order_id}').text
    assert outbox(env)[-1]['event'] == 'APROBADA'


def test_panel_rejection_reaches_bot_and_queue(env):
    chat = env.chat()
    order_id = chat.order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    chat.say(f'/cancelar {order_id} Tarda mucho')
    env.restaurant.resolve_cancellation_request(order_id, approve=False)
    status = chat.say(f'/estado {order_id}').text
    assert 'Solicitud de cancelación pendiente.' not in status and 'En preparación' in status
    assert outbox(env)[-1]['event'] == 'RECHAZADA'


def test_bot_total_matches_panel_sales(env):
    order_id = env.chat().order()                     # 2 pollos + domicilio = 83.000
    for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
        env.restaurant.update_status(order_id, status, actor=ADMIN)
    assert Analytics(env.path).report(today(), today())['totals']['completed_sales'] == 83000
    assert '✅ Entregado' in env.chat().say(f'/estado {order_id}').text


def test_discarded_draft_stays_out_of_panel(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.tap(chat.button(chat.say('/cancelar'), 'discard:'))
    assert active_order_count(env.path) == 0
    assert panel_rows(env, ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO')) == []
    assert attention_orders(env.path, datetime.now(BOGOTA) + timedelta(hours=1), 10) == ([], 0)
