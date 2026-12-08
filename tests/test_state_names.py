"""Los nombres de estado son los mismos en el bot y en el panel (fuente única: app/order_states.py)."""
import asyncio
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize
from app.order_states import STATE_NAMES, state_name
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.messages import STATUS, status_label
from dashboard.views.orders import NEXT_ACTIONS, STATES, history_state, state_label

ROOT = Path(__file__).resolve().parents[1]
CODES = ('BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO', 'CANCELADO')
EXPECTED = {'BORRADOR': 'Sin confirmar', 'EN_ESPERA': 'En espera', 'EN_PROCESO': 'En preparación',
            'ENVIADO': 'En camino', 'COMPLETADO': 'Entregado', 'CANCELADO': 'Cancelado'}


def test_shared_names_are_the_agreed_ones():
    assert STATE_NAMES == EXPECTED


@pytest.mark.parametrize('code', CODES)
def test_bot_and_panel_show_the_same_name(code):
    assert status_label(code).split(' ', 1)[1] == state_label(code) == state_name(code)


def test_every_database_state_has_a_name_on_both_sides():
    schema = (ROOT / 'app' / 'database' / 'schema.sql').read_text()
    allowed = set(re.search(r"status TEXT NOT NULL DEFAULT 'BORRADOR' CHECK \(status IN \(([^)]*)\)", schema)[1]
                  .replace("'", '').replace(' ', '').split(','))
    assert allowed == set(CODES) == set(STATUS) == set(STATES) == set(STATE_NAMES)


def test_unknown_code_is_shown_as_is():
    assert state_name('OTRO') == 'OTRO' and history_state(None) == 'Sin registrar'


def test_panel_actions_use_the_next_state_name():
    assert NEXT_ACTIONS == {'EN_ESPERA': 'Iniciar preparación', 'EN_PROCESO': 'Marcar en camino',
                            'ENVIADO': 'Marcar como entregado'}


def test_no_old_panel_names_left_in_user_facing_code():
    sources = [*(ROOT / 'dashboard').rglob('*.py'), *(ROOT / 'app').rglob('*.py')]
    old = re.compile(r"'(En proceso|Enviado|Completado|Borrador)'|Marcar como enviado|Completar pedido")
    offenders = [f'{path.relative_to(ROOT)}' for path in sources if old.search(path.read_text())]
    assert offenders == []


def test_bot_status_and_panel_history_use_same_words(tmp_path, monkeypatch):
    path = tmp_path / 'names.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    conversation = CustomerConversation(CustomerOrders(restaurant, 5000))
    session = {}

    def say(message):
        return asyncio.run(conversation.respond(123, session, message=message))

    def tap(data):
        return asyncio.run(conversation.respond(123, session, callback=data))
    say('1 pollo entero')
    say('/finalizar')
    for value in ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'):
        say(value)
    summary = tap('payment:efectivo')
    tap(next(d for _, d in summary.buttons if d.startswith('confirm:')))
    for status in ('EN_PROCESO', 'ENVIADO'):
        restaurant.update_status(1, status, actor='administrador')
    assert '🛵 En camino' in say('/estado 1').text

    monkeypatch.setenv('NAMES_DB', str(path))
    app = AppTest.from_string('''
import os
from time import monotonic
from dashboard.ui import alert_settings
from dashboard.views.orders import orders, preserve_order_filters
alert_settings()
preserve_order_filters('Pedidos')
orders(os.environ['NAMES_DB'], 'Pedidos', expiry=monotonic() + 3600)
''', default_timeout=30).run()
    next(b for b in app.button if b.key == 'open-1').click().run()
    assert not app.exception
    assert app.subheader[0].value == 'Pedido #1 · En camino'
    timeline = [t.value for t in app.text]
    assert any('En espera → En preparación' in t for t in timeline)
    assert any('En preparación → En camino' in t for t in timeline)
    assert any(b.label == 'Marcar como entregado' for b in app.button)


def test_panel_texts_name_the_state_as_customers_see_it():
    """«Ventas completadas» is the finance term; texts about the order state say «entregado(s)» and «en camino»."""
    sources = [*(ROOT / 'dashboard').rglob('*.py'), ROOT / 'app' / 'services' / 'analytics.py']
    old = re.compile(r'pedidos? completados?|enviado o completado|[Ll]os completados|fecha de finalización')
    assert [str(p.relative_to(ROOT)) for p in sources if old.search(p.read_text())] == []


def test_finance_guidance_explains_sales_are_delivered_orders():
    from app.services.analytics import _GUIDANCE
    assert _GUIDANCE[0].startswith('Ventas: pedidos entregados por fecha de entrega')
