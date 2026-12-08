"""Filtro «Solo con pago pendiente» en Pedidos e Historial (SQLite temporal, AppTest)."""
from datetime import datetime

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.catalog import Catalog
from app.services.restaurant import Restaurant
from dashboard.order_queries import ACTIVE_STATES, BOGOTA, order_page
from dashboard.views.orders import _listing_card_data, payment_line

ALL = (*ACTIVE_STATES, 'COMPLETADO', 'CANCELADO', 'BORRADOR')
SCRIPT = '''
import os
from time import monotonic
from dashboard.ui import alert_settings
from dashboard.views.orders import orders, preserve_order_filters
page = os.environ['UNPAID_PAGE']
alert_settings()
preserve_order_filters(page)
orders(os.environ['UNPAID_DB'], page, expiry=monotonic() + 3600)
'''


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / 'unpaid.sqlite3'
    initialize(path)
    service = Restaurant(path)
    customer = service.register_customer('Cliente ficticio', 999, '3000000000', 'Calle ficticia 1')
    product = Catalog(path).create_product(sku='FICT-U', name='Pollo ficticio', description='',
                                           category='Pruebas', price=20000, cost=8000, chicken_quarters=4)
    keys = iter(range(1000))

    def order(*, paid=0, status='EN_ESPERA', method='efectivo', confirm=True):
        order_id = service.create_order(customer, 'Calle ficticia 1', f'u-{next(keys)}')
        service.add_product(order_id, product, 1)
        if not confirm:
            return order_id
        service.confirm_order(order_id)
        with transaction(path) as db:
            db.execute('UPDATE orders SET payment_method = ? WHERE id = ?', (method, order_id))
        if paid:
            service.register_payment(order_id, method, paid)
        if status == 'CANCELADO':
            service.cancel_order(order_id, 'Motivo ficticio', 'administrador', refunded=paid)
        elif status != 'EN_ESPERA':
            for step in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO')[:('EN_PROCESO', 'ENVIADO', 'COMPLETADO').index(status) + 1]:
                service.update_status(order_id, step, actor='administrador')
        return order_id

    return path, order


def unpaid_ids(path, **options):
    today = datetime.now(BOGOTA).date()
    rows, _ = order_page(path, today, today, statuses=ALL, unpaid_only=True, size=100, **options)
    return sorted(row['id'] for row in rows)


def test_filter_keeps_pending_and_partial_only(shop):
    path, order = shop
    pending = order()
    partial = order(paid=5000, status='COMPLETADO')
    order(paid=20000, status='COMPLETADO')  # Fully paid.
    order(status='CANCELADO')  # Nothing to collect.
    order(confirm=False)  # Draft: not an order yet.
    assert unpaid_ids(path) == sorted([pending, partial])


def test_refunded_orders_are_not_unpaid(shop):
    path, order = shop
    order(paid=20000, status='CANCELADO')
    assert unpaid_ids(path) == []


def test_filter_combines_with_method_and_states(shop):
    path, order = shop
    cash = order(method='efectivo')
    transfer = order(method='transferencia', status='ENVIADO')
    assert unpaid_ids(path, method='transferencia') == [transfer]
    today = datetime.now(BOGOTA).date()
    rows, _ = order_page(path, today, today, statuses=('EN_ESPERA',), unpaid_only=True)
    assert [row['id'] for row in rows] == [cash]


def test_without_filter_everything_is_listed(shop):
    path, order = shop
    ids = [order(), order(paid=20000)]
    today = datetime.now(BOGOTA).date()
    rows, _ = order_page(path, today, today, statuses=ALL, size=100)
    assert sorted(row['id'] for row in rows) == sorted(ids)


@pytest.mark.parametrize('page', ['Pedidos', 'Historial'])
def test_checkbox_filters_the_listing(shop, monkeypatch, page):
    path, order = shop
    status = 'EN_ESPERA' if page == 'Pedidos' else 'COMPLETADO'
    unpaid, paid = order(status=status), order(status=status, paid=20000)
    monkeypatch.setenv('UNPAID_DB', str(path))
    monkeypatch.setenv('UNPAID_PAGE', page)
    app = AppTest.from_string(SCRIPT, default_timeout=30).run()
    shown = lambda: sorted(int(b.key.removeprefix('open-')) for b in app.button  # noqa: E731
                           if b.key and b.key.startswith('open-'))
    assert shown() == sorted([unpaid, paid])
    app.checkbox(key=f'{page}-unpaid').check().run()
    assert not app.exception and shown() == [unpaid]
    next(b for b in app.button if b.label == 'Limpiar filtros').click().run()
    assert shown() == sorted([unpaid, paid])


def test_paused_snapshot_keeps_payment_fields():
    row = {'id': 1, 'status': 'EN_ESPERA', 'created_at': '', 'confirmed_at': '', 'request_status': None,
           'items': [], 'payment_method': 'transferencia', 'payment_status': 'PARCIAL', 'receipts': 1,
           'address': 'privada'}
    data = _listing_card_data(row)
    assert 'address' not in data  # Still only list-safe fields.
    assert payment_line(data) == '💳 Eligió: transferencia · ◐ Pago recibido en parte'
