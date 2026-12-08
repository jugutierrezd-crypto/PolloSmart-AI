"""Reporte de cobranza pendiente (servicio, CSV y Estadísticas) sobre SQLite temporal."""
import csv
import sqlite3
from datetime import date, datetime
from io import StringIO

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from dashboard.order_queries import BOGOTA
from scripts import verify_demo
from scripts.seed_demo import seed

STEPS = ('EN_PROCESO', 'ENVIADO', 'COMPLETADO')


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / 'collections.sqlite3'
    initialize(path)
    service = Restaurant(path)
    customer = service.register_customer('Cliente ficticio', 999, '3000000000', 'Calle ficticia 1')
    product = Catalog(path).create_product(sku='FICT-C', name='Pollo ficticio', description='',
                                           category='Pruebas', price=20000, cost=8000, chicken_quarters=4)
    keys = iter(range(1000))

    def order(method='efectivo', *, paid=0, status='EN_ESPERA', confirmed=None, confirm=True):
        order_id = service.create_order(customer, 'Calle ficticia 1', f'c-{next(keys)}', delivery_fee=5000)
        service.add_product(order_id, product, 1)  # Total 25.000.
        if not confirm:
            return order_id
        service.confirm_order(order_id)
        with transaction(path) as db:
            db.execute('UPDATE orders SET payment_method = ? WHERE id = ?', (method, order_id))
            if confirmed:
                db.execute("UPDATE order_history SET changed_at = ? WHERE order_id = ? AND new_status = 'EN_ESPERA'",
                           (confirmed, order_id))
        if paid:
            service.register_payment(order_id, method or 'efectivo', paid)
        if status == 'CANCELADO':
            service.cancel_order(order_id, 'Motivo ficticio', 'administrador', refunded=paid)
        elif status != 'EN_ESPERA':
            for step in STEPS[:STEPS.index(status) + 1]:
                service.update_status(order_id, step, actor='administrador')
        return order_id

    return path, order


def test_outstanding_is_total_minus_received(shop):
    path, order = shop
    order()
    order(paid=10000)
    order(paid=25000)  # Fully paid: not outstanding.
    report = Analytics(path).collections()
    assert (report['due'], report['orders']) == (25000 + 15000, 2)


@pytest.mark.parametrize('kind', ['cancelled', 'draft'])
def test_cancelled_and_drafts_are_not_owed(shop, kind):
    path, order = shop
    order(status='CANCELADO') if kind == 'cancelled' else order(confirm=False)
    assert Analytics(path).collections()['orders'] == 0


def test_grouped_by_method(shop):
    path, order = shop
    order('efectivo')
    order('transferencia')
    order('transferencia', paid=5000)
    order(None)
    assert Analytics(path).collections()['by_method'] == {
        'efectivo': {'orders': 1, 'due': 25000}, 'sin método': {'orders': 1, 'due': 25000},
        'transferencia': {'orders': 2, 'due': 45000}}


def test_delivered_unpaid_is_highlighted(shop):
    path, order = shop
    order(status='COMPLETADO')
    order(status='ENVIADO')
    report = Analytics(path).collections()
    assert (report['delivered_orders'], report['delivered_due'], report['due']) == (1, 25000, 50000)


def test_days_use_bogota_confirmation_date(shop):
    path, order = shop
    order(confirmed='2026-11-02 04:30:00')  # 23:30 of 1 Nov in Bogotá.
    order(confirmed='2026-11-02 05:30:00')  # 00:30 of 2 Nov in Bogotá.
    report = Analytics(path).collections()
    assert list(report['by_day']) == [('2026-11-01', 'efectivo'), ('2026-11-02', 'efectivo')]
    assert Analytics(path).collections('2026-11-02', '2026-11-02')['due'] == 25000


def test_receipts_are_counted(shop):
    path, order = shop
    order_id = order('transferencia')
    order('transferencia')
    CustomerOrders(Restaurant(path), 0).attach_receipt(999, 'f', 'u', 'foto', order_id)
    assert Analytics(path).collections()['with_receipt'] == 1


def test_collections_do_not_change_finance_report(shop):
    path, order = shop
    order(status='COMPLETADO')
    today = datetime.now(BOGOTA).date()
    before = Analytics(path).report(today, today)
    Analytics(path).collections()
    assert Analytics(path).report(today, today) == before


def test_csv_has_no_personal_data(shop):
    path, order = shop
    order('transferencia', confirmed='2026-11-05 15:00:00')
    content = Analytics(path).collections_csv()
    assert list(csv.reader(StringIO(content))) == [['fecha_confirmacion', 'metodo', 'pedidos', 'por_cobrar'],
                                                   ['2026-11-05', 'transferencia', '1', '25000']]
    assert 'Cliente' not in content and 'Calle' not in content


def test_invalid_period_is_rejected(shop):
    path, _ = shop
    with pytest.raises(ValueError):
        Analytics(path).collections('2026-11-10', '2026-11-01')


def render(path, monkeypatch):
    monkeypatch.setenv('COLLECTIONS_DB', str(path))
    return AppTest.from_string('''
import os
from dashboard.views.reports import reports
reports(os.environ['COLLECTIONS_DB'], finance=True)
''', default_timeout=30).run()


def test_statistics_page_shows_collections(shop, monkeypatch):
    path, order = shop
    order('transferencia', status='COMPLETADO')
    app = render(path, monkeypatch)
    assert not app.exception
    assert 'Cobranza pendiente' in [s.value for s in app.subheader]
    assert any('1 pedidos ya entregados todavía no tienen el pago registrado' in w.value for w in app.warning)
    assert any(b.label == 'Descargar CSV de cobranza sin datos personales' for b in app.get('download_button'))


def test_statistics_page_without_debts(shop, monkeypatch):
    path, _ = shop
    app = render(path, monkeypatch)
    assert not app.exception and 'No hay cobros pendientes en el período.' in [s.value for s in app.info]


def test_month_collections_match_independent_recalculation(tmp_path):
    path = tmp_path / 'month.sqlite3'
    seed(path, days=10, end=date(2026, 11, 30), weekday_orders=6, weekend_orders=10, customers=12)
    failed, expected, shown = verify_demo.verify(path)
    assert failed == [] and expected['collections_due'] == shown['collections_due'] > 0
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT count(*) FROM payment_receipts').fetchone()[0] > 0
    assert Analytics(path).collections()['with_receipt'] > 0
