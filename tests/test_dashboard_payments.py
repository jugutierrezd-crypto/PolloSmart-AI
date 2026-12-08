"""Registrar pagos recibidos desde el detalle del pedido (AppTest, SQLite temporal)."""
from datetime import datetime

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.services.restaurant import Restaurant
from dashboard.order_queries import BOGOTA
from dashboard.views.orders import cop

SCRIPT = '''
import os
from time import monotonic
from dashboard.ui import alert_settings
from dashboard.views.orders import orders, preserve_order_filters
page = os.environ['PAY_PAGE']
alert_settings()
preserve_order_filters(page)
orders(os.environ['PAY_DB'], page, expiry=monotonic() + 3600)
'''
SUBMIT = 'Registrar pago recibido'


@pytest.fixture
def shop(tmp_path, monkeypatch):
    path = tmp_path / 'payments.sqlite3'
    initialize(path)
    service = Restaurant(path)
    customer = service.register_customer('Cliente ficticio', 999, '3000000000', 'Calle ficticia 1')
    product = Catalog(path).create_product(sku='FICT-PAY', name='Pollo ficticio', description='',
                                           category='Pruebas', price=20000, cost=8000, chicken_quarters=4)
    keys = iter(range(1000))

    def order(method='efectivo', status='EN_ESPERA'):
        order_id = service.create_order(customer, 'Calle ficticia 1', f'pay-{next(keys)}', delivery_fee=5000)
        service.add_product(order_id, product, 1)
        service.confirm_order(order_id)
        with transaction(path) as db:
            db.execute('UPDATE orders SET payment_method = ? WHERE id = ?', (method, order_id))
        for step in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
            if status in ('EN_ESPERA', 'CANCELADO') or ('EN_PROCESO', 'ENVIADO', 'COMPLETADO').index(step) > (
                    'EN_PROCESO', 'ENVIADO', 'COMPLETADO').index(status):
                break
            service.update_status(order_id, step, actor='administrador')
        if status == 'CANCELADO':
            service.cancel_order(order_id, 'Motivo ficticio', 'administrador')
        return order_id

    def open_detail(order_id, page='Pedidos'):
        monkeypatch.setenv('PAY_DB', str(path))
        monkeypatch.setenv('PAY_PAGE', page)
        app = AppTest.from_string(SCRIPT, default_timeout=30).run()
        next(b for b in app.button if b.key == f'open-{order_id}').click().run()
        assert not app.exception
        return app

    return type('Shop', (), dict(path=path, service=service, order=staticmethod(order),
                                 open=staticmethod(open_detail)))


def widget(widgets, label):
    return next(w for w in widgets if w.label == label)


def submit(app, *, amount=None, method=None, confirm=True):
    if amount is not None:
        widget(app.number_input, 'Monto recibido (COP)').set_value(amount)
    if method is not None:
        widget(app.selectbox, 'Método con el que pagó').set_value(method)
    widget(app.checkbox, 'Confirmo que el dinero ya se recibió').set_value(confirm)
    widget(app.button, SUBMIT).click().run()
    assert not app.exception
    return app


def texts(app):
    return [e.value for e in (*app.text, *app.caption, *app.success, *app.error)]


def test_form_shows_balance_and_defaults_to_chosen_method(shop):
    order_id = shop.order('transferencia')
    app = shop.open(order_id)
    assert f'Recibido: {cop(0)} · Saldo pendiente: {cop(25000)}' in texts(app)
    assert widget(app.selectbox, 'Método con el que pagó').value == 'transferencia'
    assert widget(app.number_input, 'Monto recibido (COP)').value == 25000


def test_full_payment_marks_order_paid(shop):
    order_id = shop.order()
    app = submit(shop.open(order_id))
    order = shop.service.get_order(order_id)
    assert order['payment_status'] == 'PAGADO' and [p['amount'] for p in order['payments']] == [25000]
    assert 'Pago registrado: el pedido quedó pagado por completo.' in texts(app)
    assert 'El pedido ya está pagado por completo.' in texts(app)
    assert not any(b.label == SUBMIT for b in app.button)


def test_partial_payments_then_complete(shop):
    order_id = shop.order()
    app = submit(shop.open(order_id), amount=10000)
    assert shop.service.get_order(order_id)['payment_status'] == 'PARCIAL'
    assert f'Pago registrado. Saldo pendiente: {cop(15000)}.' in texts(app)
    assert widget(app.number_input, 'Monto recibido (COP)').value == 15000  # Defaults follow the new balance.
    submit(app)
    assert shop.service.get_order(order_id)['payment_status'] == 'PAGADO'


def test_requires_confirmation(shop):
    order_id = shop.order()
    app = submit(shop.open(order_id), confirm=False)
    assert 'Confirmá que el dinero ya se recibió.' in texts(app)
    assert shop.service.get_order(order_id)['payments'] == []


def test_amount_cannot_exceed_balance_in_form(shop):
    app = shop.open(shop.order())
    assert widget(app.number_input, 'Monto recibido (COP)').proto.max == 25000


def test_stale_form_cannot_overpay(shop):
    order_id = shop.order()
    app = shop.open(order_id)
    shop.service.register_payment(order_id, 'efectivo', 25000)  # Another tab recorded it meanwhile.
    submit(app)
    assert 'El pedido ya está pagado por completo.' in texts(app)  # The form follows the real balance.
    assert len(shop.service.get_order(order_id)['payments']) == 1


def test_completed_order_can_be_paid_from_history(shop):
    order_id = shop.order(status='COMPLETADO')
    submit(shop.open(order_id, 'Historial'))
    assert shop.service.get_order(order_id)['payment_status'] == 'PAGADO'


@pytest.mark.parametrize('status', ['EN_PROCESO', 'ENVIADO'])
def test_active_orders_can_be_paid(shop, status):
    order_id = shop.order(status=status)
    submit(shop.open(order_id), amount=5000)
    assert shop.service.get_order(order_id)['payment_status'] == 'PARCIAL'


def test_cancelled_order_has_no_payment_form(shop):
    order_id = shop.order(status='CANCELADO')
    app = shop.open(order_id, 'Historial')
    assert not any(b.label == SUBMIT for b in app.button)
    assert not any(t.startswith('Recibido:') for t in texts(app))


def test_different_method_records_mixed_payment(shop):
    order_id = shop.order('transferencia')
    app = submit(shop.open(order_id), amount=5000, method='efectivo')
    submit(app, method='transferencia')
    order = shop.service.get_order(order_id)
    assert order['payment_method'] == 'MIXTO' and order['payment_status'] == 'PAGADO'


def test_payment_counts_as_received_without_changing_sales(shop):
    order_id = shop.order(status='COMPLETADO')
    today = datetime.now(BOGOTA).date()
    before = Analytics(shop.path).report(today, today)['totals']
    submit(shop.open(order_id, 'Historial'))
    after = Analytics(shop.path).report(today, today)['totals']
    assert after['payments_received'] == before['payments_received'] + 25000
    assert after['completed_sales'] == before['completed_sales']


def test_board_card_shows_received_after_payment(shop):
    order_id = shop.order()
    app = submit(shop.open(order_id))
    widget(app.button, 'Volver al listado').click().run()
    assert '💳 Eligió: efectivo · ✅ Pago recibido' in [c.value for c in app.caption]
