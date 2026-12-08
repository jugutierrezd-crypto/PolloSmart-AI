"""Bloque 3: pago elegido vs recibido, alertas de nuevos y producto agotado en el panel (AppTest, SQLite temporal)."""
from datetime import UTC, datetime, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.catalog import Catalog
from app.services.restaurant import Restaurant
from dashboard.order_queries import BOGOTA, attention_orders, new_order_count
from dashboard.views.orders import payment_line

SCRIPT = '''
import os
from time import monotonic
import streamlit as st
from dashboard.ui import alert_settings
from dashboard.views.home import home
from dashboard.views.orders import orders, preserve_order_filters
from dashboard.views.products import products
from dashboard.views.reports import reports

path, page = os.environ['BLOCK3_DB'], os.environ['BLOCK3_PAGE']
alert_settings()
if page == 'Inicio':
    home(path, expiry=monotonic() + 3600)
elif page in ('Pedidos', 'Historial'):
    preserve_order_filters(page)
    orders(path, page, expiry=monotonic() + 3600)
elif page == 'Productos':
    products(path)
else:
    reports(path, finance=True)
'''


@pytest.fixture
def shop(tmp_path, monkeypatch):
    path = tmp_path / 'block3.sqlite3'
    initialize(path)
    service = Restaurant(path)
    customer = service.register_customer('Cliente ficticio', 999, '3000000000', 'Calle ficticia 1')
    product = Catalog(path).create_product(sku='FICT-1', name='Pollo ficticio', description='', category='Pruebas',
                                           price=20000, cost=8000, chicken_quarters=4)
    keys = iter(range(1000))

    def order(method='efectivo', *, minutes_ago=0, paid=0):
        order_id = service.create_order(customer, 'Calle ficticia 1', f'block3-{next(keys)}')
        service.add_product(order_id, product, 1)
        service.confirm_order(order_id)
        with transaction(path) as db:
            db.execute('UPDATE orders SET payment_method = ? WHERE id = ?', (method, order_id))
            stamp = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%d %H:%M:%S')
            db.execute("UPDATE order_history SET changed_at = ? WHERE order_id = ? AND new_status = 'EN_ESPERA'",
                       (stamp, order_id))
        if paid:
            service.register_payment(order_id, method, paid)
        return order_id

    def open(page):
        monkeypatch.setenv('BLOCK3_DB', str(path))
        monkeypatch.setenv('BLOCK3_PAGE', page)
        app = AppTest.from_string(SCRIPT, default_timeout=30).run()
        assert not app.exception
        return app

    return type('Shop', (), {'path': path, 'service': service, 'product': product, 'order': staticmethod(order),
                             'open': staticmethod(open)})


def texts(app):
    return [item.value for item in (*app.caption, *app.text, *app.warning, *app.info, *app.success, *app.error)]


@pytest.mark.parametrize('status, expected', [
    ('PENDIENTE', '⏳ Pago pendiente'), ('PARCIAL', '◐ Pago recibido en parte'), ('PAGADO', '✅ Pago recibido'),
    ('REEMBOLSO_PARCIAL', '↩️ Reembolso parcial'), ('REEMBOLSADO', '↩️ Reembolsado')])
def test_payment_line_separates_choice_from_receipt(status, expected):
    assert payment_line({'payment_method': 'transferencia', 'payment_status': status}) == (
        f'💳 Eligió: transferencia · {expected}')


def test_payment_line_without_method_and_mixed():
    assert payment_line({'payment_method': None, 'payment_status': 'PENDIENTE'}) == (
        '💳 Sin método elegido · ⏳ Pago pendiente')
    assert payment_line({'payment_method': 'MIXTO', 'payment_status': 'PAGADO'}) == '💳 Eligió: mixto · ✅ Pago recibido'


def test_board_cards_show_chosen_method_and_received_state(shop):
    shop.order('transferencia')
    shop.order('efectivo', paid=20000)
    shown = texts(shop.open('Pedidos'))
    assert '💳 Eligió: transferencia · ⏳ Pago pendiente' in shown
    assert '💳 Eligió: efectivo · ✅ Pago recibido' in shown


def test_order_detail_explains_method_is_not_payment(shop):
    order_id = shop.order('transferencia')
    app = shop.open('Pedidos')
    next(b for b in app.button if b.key == f'open-{order_id}').click().run()
    assert not app.exception
    detail = '\n'.join(texts(app))
    assert '💳 Eligió: transferencia · ⏳ Pago pendiente' in detail
    assert 'el pago cuenta como recibido solo cuando se registra' in detail


def test_payment_display_does_not_change_finance_formulas(shop):
    from app.services.analytics import Analytics
    shop.order('efectivo', paid=20000)
    today = datetime.now(BOGOTA).date()
    before = Analytics(shop.path).report(today, today)
    shop.open('Pedidos')
    assert Analytics(shop.path).report(today, today) == before


def test_new_order_count_excludes_delayed_orders(shop):
    shop.order(minutes_ago=1)
    shop.order(minutes_ago=2)
    late = shop.order(minutes_ago=60)
    now = datetime.now(BOGOTA)
    assert new_order_count(shop.path, now, 15) == 2
    rows, total = attention_orders(shop.path, now, 15)
    assert total == 1 and rows[0]['id'] == late  # Delayed ones keep coming from the existing rule.


def test_new_order_count_ignores_other_states(shop):
    order_id = shop.order()
    shop.service.update_status(order_id, 'EN_PROCESO', actor='administrador')
    assert new_order_count(shop.path, datetime.now(BOGOTA), 15) == 0


def test_home_alerts_new_and_delayed_orders(shop):
    shop.order()
    shop.order(minutes_ago=60)
    shown = texts(shop.open('Inicio'))
    assert '1 pedido nuevo espera que lo aceptes en Pedidos.' in shown
    assert any(w.icon == '🆕' for w in shop.open('Inicio').warning)
    assert '1 pedido requiere atención.' in shown


def test_home_alert_plural_and_absent(shop):
    assert not any('pedido nuevo' in text or 'pedidos nuevos' in text for text in texts(shop.open('Inicio')))
    shop.order()
    shop.order()
    assert '2 pedidos nuevos esperan que los aceptes en Pedidos.' in texts(shop.open('Inicio'))


def test_mark_product_sold_out_and_back(shop):
    app = shop.open('Productos')
    button = next(b for b in app.button if b.key == f'catalog-stock-{shop.product}')
    assert button.label.startswith('🚫 Marcar agotado')
    button.click().run()
    assert not app.exception
    assert shop.product not in [p['id'] for p in shop.service.available_products()]
    assert 'Agotado · no aparece en el bot' in texts(app)
    assert any('quedó agotado' in text for text in texts(app))
    button = next(b for b in app.button if b.key == f'catalog-stock-{shop.product}')
    assert button.label.startswith('✅ Volver a ofrecer')
    button.click().run()
    assert shop.product in [p['id'] for p in shop.service.available_products()]
    assert any('volvió a la carta del bot' in text for text in texts(app))


def test_sold_out_toggle_keeps_order_history(shop):
    order_id = shop.order()
    before = shop.service.get_order(order_id)
    app = shop.open('Productos')
    next(b for b in app.button if b.key == f'catalog-stock-{shop.product}').click().run()
    assert shop.service.get_order(order_id) == before


@pytest.mark.parametrize('page', ['Inicio', 'Pedidos', 'Historial', 'Productos', 'Reportes'])
def test_views_load_without_exceptions(shop, page):
    shop.order('transferencia')
    shop.order('efectivo', minutes_ago=60, paid=20000)
    app = shop.open(page)
    assert not app.error
