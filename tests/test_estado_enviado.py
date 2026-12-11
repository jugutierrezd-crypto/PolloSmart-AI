"""«Enviado» es el último estado: transiciones, avisos, cancelaciones, finanzas y migración v5."""
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.agents.admin.mining_assistant import _monthly_summary
from app.database.sqlite import initialize, transaction
from app.order_states import STATE_NAMES
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.ml_mining import DataMiningService
from app.services.restaurant import NEXT_STATUS, Restaurant

ROOT = Path(__file__).resolve().parents[1]
OWNER = 777
TODAY = datetime.now(ZoneInfo('America/Bogota')).date()  # Reports group by Bogotá day, not the system's.


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / 'enviado.sqlite3'
    initialize(path)
    service = Restaurant(path)
    customer = service.register_customer('Cliente ficticio', OWNER, '3000000000', 'Calle ficticia 1')
    product = Catalog(path).create_product(sku='FICT-E', name='Pollo ficticio', description='',
                                           category='Pruebas', price=20000, cost=8000, chicken_quarters=4)

    def order(key):
        order_id = service.create_order(customer, 'Calle ficticia 1', key, delivery_fee=5000)
        service.add_product(order_id, product, 1)  # Total 25.000.
        service.confirm_order(order_id)
        return order_id

    return path, service, order


def events(path):
    with closing(sqlite3.connect(path)) as db:
        return [row[0] for row in db.execute('SELECT event FROM telegram_outbox ORDER BY id')]


def test_chain_ends_in_sent_with_one_notice_per_step(shop):
    path, service, order = shop
    order_id = order('e-1')
    assert NEXT_STATUS == {'EN_ESPERA': 'EN_PROCESO', 'EN_PROCESO': 'ENVIADO'}
    for status in ('EN_PROCESO', 'ENVIADO'):
        service.update_status(order_id, status, actor='administrador')
    assert service.get_order(order_id)['status'] == 'ENVIADO'
    assert [row['new_status'] for row in service.history(order_id)] == [
        'BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO']
    assert events(path) == ['EN_PROCESO', 'ENVIADO']  # No delivery notice exists.
    for target in ('COMPLETADO', 'ENVIADO', 'EN_PROCESO'):
        with pytest.raises(ValueError, match='Invalid or unauthorized order transition'):
            service.update_status(order_id, target, actor='administrador')
    assert events(path) == ['EN_PROCESO', 'ENVIADO']


def test_no_delivered_state_or_text_is_left():
    assert 'COMPLETADO' not in STATE_NAMES and STATE_NAMES['ENVIADO'] == 'Enviado'
    old = re.compile(r'COMPLETADO|[Ee]ntregad|[Ee]n camino')
    allowed = {ROOT / 'app' / 'database' / 'sqlite.py'}  # Only the migration may name the old state.
    sources = [*(ROOT / 'app').rglob('*.py'), *(ROOT / 'app').rglob('*.json'), *(ROOT / 'app').rglob('*.sql'),
               *(ROOT / 'dashboard').rglob('*.py'), *(ROOT / 'scripts').rglob('*.py')]
    assert [str(p.relative_to(ROOT)) for p in sources if p not in allowed and old.search(p.read_text())] == []


def test_cancellation_rules_by_state(shop):
    path, service, order = shop
    customer = CustomerOrders(service, 5000)
    preparing, sent = order('e-2'), order('e-3')
    for number in (preparing, sent):
        service.update_status(number, 'EN_PROCESO', actor='administrador')
    service.update_status(sent, 'ENVIADO', actor='administrador')
    assert customer.cancel(OWNER, preparing, 'Motivo') == 'Solicitud registrada. El restaurante debe aprobarla.'
    with pytest.raises(ValueError, match='ya fue enviado'):
        customer.cancel(OWNER, sent, 'Motivo')
    assert service.get_order(sent)['cancellation_request'] is None
    with pytest.raises(ValueError):
        service.cancel_order(sent, 'Motivo', 'administrador')
    assert service.get_order(sent)['status'] == 'ENVIADO'


def test_finance_counts_sent_orders_as_sales_and_drafts_and_preparing_as_none(shop):
    path, service, order = shop
    sent, preparing = order('e-4'), order('e-5')
    service.update_status(preparing, 'EN_PROCESO', actor='administrador')
    for status in ('EN_PROCESO', 'ENVIADO'):
        service.update_status(sent, status, actor='administrador')
    totals = Analytics(path).report(TODAY, TODAY)['totals']
    assert (totals['completed_orders'], totals['completed_sales'], totals['product_cost']) == (1, 25000, 8000)
    due = Analytics(path).collections()
    assert (due['sent_orders'], due['sent_due'], due['due']) == (1, 25000, 50000)


def test_migration_v5_merges_delivered_into_sent_and_keeps_dates(tmp_path):
    path = tmp_path / 'legacy.sqlite3'
    initialize(path)
    service = Restaurant(path)
    customer = service.register_customer('Cliente ficticio', OWNER, '3000000000', 'Calle ficticia 1')
    product = Catalog(path).create_product(sku='FICT-M', name='Pollo ficticio', description='',
                                           category='Pruebas', price=20000, cost=8000, chicken_quarters=4)
    ids = []
    for number in range(3):
        order_id = service.create_order(customer, 'Calle ficticia 1', f'm-{number}', delivery_fee=5000)
        service.add_product(order_id, product, 1)
        service.confirm_order(order_id)
        ids.append(order_id)
    done, sent, waiting = ids
    for status in ('EN_PROCESO', 'ENVIADO'):
        service.update_status(done, status, actor='administrador')
    for status in ('EN_PROCESO', 'ENVIADO'):
        service.update_status(sent, status, actor='administrador')
    # Rebuild the v4 shape: CHECK that still allows COMPLETADO, one closed order with its two history rows.
    with transaction(path, foreign_keys=False) as db:
        create = db.execute("SELECT sql FROM sqlite_schema WHERE name = 'orders'").fetchone()[0]
        db.execute(create.replace('orders (', 'orders_old (', 1).replace("'ENVIADO', 'CANCELADO'",
                                                                        "'ENVIADO', 'COMPLETADO', 'CANCELADO'"))
        names = ', '.join(r['name'] for r in db.execute('PRAGMA table_info(orders)'))
        db.execute(f'INSERT INTO orders_old ({names}) SELECT {names} FROM orders')
        db.execute('DROP TABLE orders')
        db.execute('ALTER TABLE orders_old RENAME TO orders')
        db.execute("UPDATE orders SET status = 'COMPLETADO' WHERE id = ?", (done,))
        db.execute("""INSERT INTO order_history (order_id, old_status, new_status, changed_at, actor)
                      VALUES (?, 'ENVIADO', 'COMPLETADO', '2026-05-02 15:00:00', 'administrador')""", (done,))
        db.execute("""INSERT INTO telegram_outbox (event_key, event, order_id, chat_id, message)
                      VALUES ('order:%d:COMPLETADO', 'COMPLETADO', ?, 1, 'Pedido entregado')""" % done, (done,))
        db.execute('PRAGMA user_version = 4')

    initialize(path)

    backups = list(tmp_path.glob('legacy.sqlite3.*.bak'))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as old:
        assert old.execute('PRAGMA user_version').fetchone() == (4,)
        assert old.execute('SELECT status FROM orders WHERE id = ?', (done,)).fetchone() == ('COMPLETADO',)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (5,)
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert 'COMPLETADO' not in db.execute("SELECT sql FROM sqlite_schema WHERE name = 'orders'").fetchone()[0]
        assert dict(db.execute('SELECT id, status FROM orders')) == {done: 'ENVIADO', sent: 'ENVIADO',
                                                                      waiting: 'EN_ESPERA'}
        history = db.execute('''SELECT old_status, new_status, changed_at FROM order_history
                                WHERE order_id = ? ORDER BY id''', (done,)).fetchall()
        assert [(o, n) for o, n, _ in history] == [(None, 'BORRADOR'), ('BORRADOR', 'EN_ESPERA'),
                                                   ('EN_ESPERA', 'EN_PROCESO'), ('EN_PROCESO', 'ENVIADO')]
        assert history[-1][2] == '2026-05-02 15:00:00'
        assert db.execute("SELECT count(*) FROM telegram_outbox WHERE event = 'COMPLETADO'").fetchone() == (0,)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE orders SET status = 'COMPLETADO' WHERE id = ?", (done,))
    sales = Analytics(path).report(date(2026, 5, 2), date(2026, 5, 2))['totals']
    assert (sales['completed_orders'], sales['completed_sales']) == (1, 25000)
    initialize(path)  # Idempotent: already v5, no second backup.
    assert len(list(tmp_path.glob('legacy.sqlite3.*.bak'))) == 1


def test_data_mining_counts_sent_orders_as_sales(shop):
    path, service, order = shop
    order_id = order('e-6')
    for status in ('EN_PROCESO', 'ENVIADO'):
        service.update_status(order_id, status, actor='administrador')
    mining = DataMiningService(path)
    row = mining.anonymized_orders_dataframe().iloc[0]
    assert row['completed_date'] == TODAY
    month = _monthly_summary(mining)['months'][0]
    assert (month['completed_orders'], month['completed_sales_cop']) == (1, 25000)
