"""Bloque 4: base de demostración FICTICIA (scripts/seed_demo.py) y verificación del panel (scripts/verify_demo.py)."""
import sqlite3
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from scripts import seed_demo, verify_demo
from scripts.seed_demo import Refused, seed

END = date(2026, 11, 30)  # Fixed past day: fully repeatable.
SMALL = dict(days=7, end=END, weekday_orders=4, weekend_orders=8, customers=10)

SCRIPT = '''
import os
from time import monotonic
from dashboard.ui import alert_settings
from dashboard.views.home import home
from dashboard.views.orders import orders, preserve_order_filters
from dashboard.views.products import products
from dashboard.views.reports import reports
path, page = os.environ['DEMO_DB'], os.environ['DEMO_PAGE']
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


def dump(path):
    """Everything except the random internal draft keys, which are not business data."""
    with sqlite3.connect(path) as db:
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                               "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        result = {}
        for table in tables:
            columns = [row[1] for row in db.execute(f'PRAGMA table_xinfo({table})') if row[1] != 'request_key']
            result[table] = db.execute(f'SELECT {", ".join(columns)} FROM {table} ORDER BY rowid').fetchall()
        return result


@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    path = tmp_path_factory.mktemp('demo') / 'demo.sqlite3'
    summary = seed(path, **SMALL)
    return path, summary


def rows(path, sql, params=()):
    with sqlite3.connect(path) as db:
        return db.execute(sql, params).fetchall()


def test_refuses_real_database_path():
    with pytest.raises(Refused, match='base real'):
        seed(seed_demo.REAL_DB, **SMALL)


def test_refuses_any_file_named_like_the_real_database(tmp_path):
    with pytest.raises(Refused, match='base real'):
        seed(tmp_path / 'pollosmart.sqlite3', **SMALL)
    assert not (tmp_path / 'pollosmart.sqlite3').exists()


def test_refuses_existing_database_with_real_looking_data(tmp_path):
    path = tmp_path / 'other.sqlite3'
    initialize(path)
    Restaurant(path).register_customer('Ana', 1, '3000000000', 'Calle 1')
    before = path.read_bytes()
    with pytest.raises(Refused, match='no son ficticios'):
        seed(path, replace=True, **SMALL)
    assert path.read_bytes() == before


def test_refuses_existing_demo_without_replace_and_recreates_with_it(demo, tmp_path):
    path = tmp_path / 'again.sqlite3'
    seed(path, **SMALL)
    with pytest.raises(Refused, match='--replace'):
        seed(path, **SMALL)
    seed(path, replace=True, **SMALL)
    assert dump(path) == dump(demo[0])


def test_refuses_non_database_file(tmp_path):
    path = tmp_path / 'notes.sqlite3'
    path.write_text('no es una base')
    with pytest.raises(Refused):
        seed(path, replace=True, **SMALL)
    assert path.read_text() == 'no es una base'


def test_same_seed_gives_same_data_and_other_seed_differs(demo, tmp_path):
    seed(tmp_path / 'other.sqlite3', seed_value=7, **SMALL)
    assert dump(tmp_path / 'other.sqlite3') != dump(demo[0])


@pytest.mark.parametrize('bad', [dict(days=0), dict(weekday_orders=-1), dict(customers=2)])
def test_invalid_parameters(tmp_path, bad):
    with pytest.raises(ValueError):
        seed(tmp_path / 'bad.sqlite3', **{**SMALL, **bad})


def test_people_are_fictitious(demo):
    path, _ = demo
    for name, phone, address in rows(path, 'SELECT name, phone, address FROM customers'):
        assert name.startswith('FICTICIO Cliente ')
        assert phone == '' or phone.startswith('0000000')
        assert address == '' or address.startswith('FICTICIO')
    for name, phone, address, notes in rows(path, '''SELECT customer_name, customer_phone, address, notes
                                                     FROM orders WHERE status <> 'BORRADOR' '''):
        assert name.startswith('FICTICIO') and phone.startswith('0000000') and address.startswith('FICTICIO')
        assert notes in ('', 'FICTICIO: sin cebolla')
    assert all(description.startswith('FICTICIO') for (description,) in rows(path, 'SELECT description FROM expenses'))


def test_no_telegram_notice_left_to_send(demo):
    assert rows(demo[0], 'SELECT count(*) FROM telegram_outbox WHERE sent_at IS NULL') == [(0,)]
    assert rows(demo[0], 'SELECT count(*) FROM telegram_outbox')[0][0] > 0


def test_covers_states_methods_payments_and_cancellations(demo):
    path, summary = demo
    assert set(summary['states']) == {'BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO', 'CANCELADO'}
    assert {m for (m,) in rows(path, "SELECT DISTINCT payment_method FROM orders WHERE status <> 'BORRADOR'")} == {
        'efectivo', 'transferencia'}
    statuses = {s for (s,) in rows(path, 'SELECT DISTINCT payment_status FROM orders')}
    assert {'PAGADO', 'PENDIENTE'} <= statuses
    assert rows(path, "SELECT count(*) FROM cancellation_requests WHERE status = 'PENDIENTE' "
                      'AND rejected_at IS NULL')[0][0] == 1


def test_one_product_sold_out_and_hidden_from_bot(demo):
    path, summary = demo
    offered = [p['name'] for p in CustomerOrders(Restaurant(path), 5000).products()]
    assert summary['sold_out'] == 'Porción de arroz' and summary['sold_out'] not in offered


def test_timestamps_inside_period_and_in_order(demo):
    path, summary = demo
    for (stamp,) in rows(path, "SELECT changed_at FROM order_history WHERE new_status = 'EN_ESPERA'"):
        day = verify_demo.local_day(stamp)
        assert date.fromisoformat(summary['start']) <= day <= END
    bad = rows(path, '''SELECT count(*) FROM order_history a JOIN order_history b
                        ON a.order_id = b.order_id AND a.id < b.id AND a.changed_at > b.changed_at''')
    assert bad == [(0,)]


def test_panel_matches_independent_recalculation(demo, capsys):
    failed, expected, shown = verify_demo.verify(demo[0])
    assert failed == [] and expected == shown
    assert 'Resultado: todo correcto' in capsys.readouterr().out


def test_recalculation_detects_a_wrong_figure(demo, tmp_path):
    copy = tmp_path / 'tampered.sqlite3'
    copy.write_bytes(demo[0].read_bytes())
    with sqlite3.connect(copy) as db:  # Simulate a wrong stored cost the panel would show.
        db.execute("UPDATE order_items SET unit_cost = unit_cost + 1 WHERE id = (SELECT min(id) FROM order_items)")
    expected = verify_demo.recompute(copy, date(2026, 11, 24), END)
    assert expected['product_cost'] != verify_demo.recompute(demo[0], date(2026, 11, 24), END)['product_cost']


@pytest.mark.parametrize('page', ['Inicio', 'Pedidos', 'Historial', 'Productos', 'Reportes'])
def test_dashboard_views_load_on_demo(demo, monkeypatch, page):
    monkeypatch.setenv('DEMO_DB', str(demo[0]))
    monkeypatch.setenv('DEMO_PAGE', page)
    app = AppTest.from_string(SCRIPT, default_timeout=60).run()
    assert not app.exception and not app.error


def test_cli_prints_summary(tmp_path, capsys):
    seed_demo.main(['--db', str(tmp_path / 'cli.sqlite3'), '--days', '2', '--end', '2026-11-30',
                    '--weekday-orders', '1', '--weekend-orders', '2', '--customers', '6'])
    out = capsys.readouterr().out
    assert 'Base FICTICIA creada' in out and 'agotado: Porción de arroz' in out


@pytest.mark.parametrize('end, rents', [(date(2026, 11, 30), 1), (date(2026, 12, 7), 1), (date(2026, 12, 31), 0),
                                        (date(2026, 11, 15), 0)])
def test_rent_charged_once_per_month_inside_period(tmp_path, end, rents):
    path = tmp_path / 'rent.sqlite3'
    seed(path, days=30 if end != date(2026, 11, 15) else 14, end=end, weekday_orders=0, weekend_orders=0, customers=4)
    assert rows(path, "SELECT count(*) FROM expenses WHERE category = 'Arriendo'") == [(rents,)]


def test_invalid_profile_is_rejected(tmp_path):
    with pytest.raises(ValueError, match='Perfil'):
        seed(tmp_path / 'bad-profile.sqlite3', profile='unknown', **SMALL)


def test_realistic_profile_generates_trend_segments_and_passes_verification(tmp_path, capsys):
    path = tmp_path / 'realistic.sqlite3'
    summary = seed(path, days=90, end=END, weekday_orders=6, weekend_orders=10, customers=36,
                   profile='realistic', seed_value=2026)
    assert summary['profile'] == 'realistic'
    # Must remain 100% consistent with dashboard accounting and independent SQL recomputation.
    failed, expected, shown = verify_demo.verify(path)
    assert failed == [] and expected == shown
    assert 'Resultado: todo correcto' in capsys.readouterr().out

    # Daily volumes must vary naturally (not flat constants) and show growth from first third to last third.
    daily = rows(path, '''SELECT date(created_at, '-5 hours') AS d, count(*)
                          FROM orders WHERE status <> 'BORRADOR'
                          GROUP BY d ORDER BY d''')
    counts = [c for _, c in daily]
    assert len(set(counts)) > 4
    third = len(counts) // 3
    assert sum(counts[-third:]) > sum(counts[:third])

    # Customer profiles must separate clearly across average ticket and transfer share (for PCA + K-Means).
    profiles = rows(path, '''SELECT c.id, count(*), avg(o.total),
                                    avg(CASE WHEN o.payment_method = 'transferencia' THEN 1.0 ELSE 0.0 END)
                             FROM orders o JOIN customers c ON c.id = o.customer_id
                             WHERE o.status <> 'BORRADOR'
                             GROUP BY c.id HAVING count(*) >= 3''')
    avg_tickets = [row[2] for row in profiles]
    transfer_shares = [row[3] for row in profiles]
    assert max(avg_tickets) > min(avg_tickets) * 1.8
    assert max(transfer_shares) - min(transfer_shares) >= 0.5


def test_realistic_profile_is_repeatable(tmp_path):
    first = tmp_path / 'r1.sqlite3'
    second = tmp_path / 'r2.sqlite3'
    params = dict(days=14, end=END, weekday_orders=4, weekend_orders=7, customers=16, profile='realistic')
    seed(first, **params)
    seed(second, **params)
    assert dump(first) == dump(second)
