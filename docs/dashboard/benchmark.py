"""Measure dashboard query latency on an isolated synthetic SQLite database.

Run from the checkout being measured: PYTHONPATH=. python docs/dashboard/benchmark.py
Use the original benchmark at d335c33 for a checkout without active-board mode.
"""
import csv
import sqlite3
import statistics
import sys
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import partial
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.database import sqlite as database
from app.database.sqlite import initialize
from app.services.analytics import Analytics
from dashboard import order_queries
from dashboard.order_queries import ACTIVE_STATES, attention_orders, order_page

FIRST = date(2025, 1, 1)
LAST = date(2025, 1, 10)
HISTORY = ('COMPLETADO', 'CANCELADO')  # Default Historial filter.
PAGE_SIZE = 12
LOCK_TIMEOUT_MS = 50


def seed(path):
    initialize(path)
    now = datetime(2025, 1, 10, 12, tzinfo=timezone.utc)
    stamp = now.strftime('%Y-%m-%d %H:%M:%S')
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('''INSERT INTO customers (id,name,telegram_id,phone,address,registered_at)
                      VALUES (1,?,?,?,?,?)''', ('Synthetic', 123, '000', 'Synthetic', stamp))
        db.executemany("""INSERT INTO orders
            (id,customer_id,request_key,address,created_at,subtotal,delivery_fee,discount,status)
            VALUES (?,1,?,'Synthetic',?,42000,0,0,?)""",
            ((n, str(n), stamp, 'EN_ESPERA' if n % 2 else 'COMPLETADO') for n in range(1, 10_001)))
        db.executemany("""INSERT INTO order_items
            (order_id,product_id,quantity,unit_price,unit_cost,chicken_quarters)
            VALUES (?,1,1,42000,20000,4)""", ((n,) for n in range(1, 10_001)))
        db.executemany("""INSERT INTO order_history (order_id,old_status,new_status,changed_at,actor)
            VALUES (?,'BORRADOR','EN_ESPERA',?,'cliente')""", ((n, stamp) for n in range(1, 10_001)))
        db.executemany("""INSERT INTO order_history (order_id,old_status,new_status,changed_at,actor)
            VALUES (?,'ENVIADO','COMPLETADO',?,'administrador')""", ((n, stamp) for n in range(2, 10_001, 2)))
    return now.astimezone(ZoneInfo('America/Bogota')).date()


def seed_mixed(path):
    initialize(path)
    # Assign contiguous ID blocks to states and interleave ten Bogotá dates in each.
    blocks = zip((*ACTIVE_STATES, *HISTORY), (5_000, 50, 50, 2_500, 2_400), strict=True)
    orders, events, cancellations = [], [], []
    order_id = 0
    for status, count in blocks:
        for _ in range(count):
            day = FIRST + timedelta(days=order_id % 10)
            order_id += 1
            orders.append((order_id, str(order_id), f'{day} 12:00:00', status,
                           'Synthetic-private-address', 'Synthetic-private-name',
                           'Synthetic-private-phone', 'Synthetic-private-note'))
            progress = (*ACTIVE_STATES, 'COMPLETADO')
            states = (('EN_ESPERA', 'CANCELADO') if status == 'CANCELADO'
                      else progress[:progress.index(status) + 1])
            for hour, (old, new) in enumerate(zip(('BORRADOR', *states), states), start=12):
                events.append((order_id, old, new, f'{day} {hour}:00:00',
                               'cliente' if old == 'BORRADOR' else 'administrador'))
            if status == 'CANCELADO':
                cancellations.append((order_id, f'{day} 13:00:00', 'Synthetic-private-reason'))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('''INSERT INTO customers (id,name,telegram_id,phone,address,registered_at)
                      VALUES (1,?,?,?,?,?)''',
                   ('Synthetic customer', 1, 'Synthetic phone', 'Synthetic address', f'{FIRST} 12:00:00'))
        db.executemany('''INSERT INTO orders (id,customer_id,request_key,created_at,status,address,
                       customer_name,customer_phone,notes,subtotal,delivery_fee,discount)
                       VALUES (?,1,?,?,?,?,?,?,?,42000,0,0)''', orders)
        db.executemany('''INSERT INTO order_history (order_id,old_status,new_status,changed_at,actor)
                          VALUES (?,?,?,?,?)''', events)
        db.executemany('''INSERT INTO order_items (order_id,product_id,quantity,unit_price,unit_cost,chicken_quarters)
                          VALUES (?,1,1,42000,20000,4)''', ((row[0],) for row in orders))
        db.executemany('''INSERT INTO cancellations (order_id,cancelled_at,reason,actor,order_value,incurred_cost,refunded)
                          VALUES (?,?,?,'administrador',42000,0,0)''', cancellations)


def measure(label, run, validate):
    durations = []
    for n in range(26):
        start = perf_counter()
        result = run()
        elapsed = (perf_counter() - start) * 1_000
        if not validate(result):
            raise AssertionError(f'Unexpected result: {label}')
        if n:
            durations.append(elapsed)
    print(f'{label}: median={statistics.median(durations):.2f} ms p95={sorted(durations)[23]:.2f} ms')


def active_board_refresh(path, today, statuses):
    # The deployed board queries one column at a time, with 12 cards per page.
    return tuple(order_page(path, today, today, statuses=(status,), size=12, active_board=True)
                 for status in statuses)


def validate_active_board_refresh(result):
    if len(result) != 3 or result[1:] != (([], False), ([], False)):
        return False
    rows, more = result[0]
    # The seed gives every waiting order the same timestamp and an odd ID.
    return more is True and [row['id'] for row in rows] == list(range(1, 24, 2))


def run_legacy():
    with TemporaryDirectory(prefix='pollosmart-legacy-') as directory:
        path = Path(directory) / 'benchmark.sqlite3'
        today = seed(path)
        print(f'Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}, 10,000 orders, warmup=1, runs=25')
        active = ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO')
        measure('Active first page', lambda: order_page(path, today, today, statuses=active),
                lambda result: bool(result[0]) and result[1])
        measure('Active search without a match',
                lambda: order_page(path, today, today, statuses=active, search='does not exist'),
                lambda result: result == ([], False))
        measure('Today report', lambda: Analytics(path).report(today, today),
                lambda report: report['totals']['completed_orders'] == 5_000)
        measure('Active board refresh (three columns, first page)',
                lambda: active_board_refresh(path, today, active), validate_active_board_refresh)


def page_matches(result, ids, more):
    if result is None:
        return False
    rows, has_more = result
    return (has_more is more and [row['id'] for row in rows] == list(ids)
            and all([(item['order_id'], item['quantity']) for item in row['items']] == [(row['id'], 1)]
                    for row in rows))


def ready_initialize(path):
    initialize(path)
    return True


def writer_lock_probe(path):
    # Scope the shortened connection timeout to initialize's connections, not sqlite3 globally.
    bounded = SimpleNamespace(connect=partial(sqlite3.connect, timeout=LOCK_TIMEOUT_MS / 1_000),
                              Row=sqlite3.Row)
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute('BEGIN IMMEDIATE')
        with patch.object(database, 'sqlite3', bounded):
            try:
                initialize(path)
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                return error.sqlite_errorcode
    return True


def seed_v2(path):
    # Empty application history plus one edited catalog row to verify preservation.
    schema = Path(database.__file__).with_name('schema.sql').read_text(encoding='utf-8')
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(schema)
        db.execute('PRAGMA user_version = 2')
        db.execute('''INSERT INTO products (sku, name, description, category, price, cost, chicken_quarters)
                      VALUES ('synthetic', 'Synthetic', '', 'Synthetic', 41000, 23000, 4)''')
    return path


def migrate_next(paths):
    path = next(paths)
    initialize(path)
    return path


def migration_matches(path):
    backups = list(path.parent.glob(f'{path.name}.*.bak'))
    if len(backups) != 1:
        return False
    with closing(sqlite3.connect(path)) as db, closing(sqlite3.connect(backups[0])) as backup:
        return (db.execute('PRAGMA user_version').fetchone() == (4,)
                and backup.execute('PRAGMA user_version').fetchone() == (2,)
                and db.execute('SELECT sku, price FROM products').fetchall() == [('synthetic', 41000)]
                and db.execute('PRAGMA foreign_key_check').fetchall() == [])


def run_migration():
    with TemporaryDirectory(prefix='pollosmart-v2-') as directory:
        root = Path(directory)
        locked = seed_v2(root / 'locked.sqlite3')
        before = locked.read_bytes()
        measure(f'V2 | Writer-lock initialize (SQLITE_BUSY, timeout={LOCK_TIMEOUT_MS} ms)',
                partial(writer_lock_probe, locked), lambda result: result == sqlite3.SQLITE_BUSY)
        assert locked.read_bytes() == before and list(root.iterdir()) == [locked]
        paths = iter([seed_v2(root / f'v2-{n}.sqlite3') for n in range(26)])
        measure('V2 | Uncontended migration (including backup)', partial(migrate_next, paths), migration_matches)


def report_matches(report, day):
    return (list(report['by_date']) == [day.isoformat()]
            and report['by_state'] == dict(zip((*ACTIVE_STATES, *HISTORY), (500, 5, 5, 250, 240), strict=True))
            and report['totals']['completed_orders'] == 250
            and report['totals']['completed_sales'] == 10_500_000
            and report['totals']['product_cost'] == 5_000_000
            and report['cancellation_count'] == 240
            and report['completeness']['completion_date_fallbacks'] == 0)


def csv_matches(result):
    if result is None:
        return False
    rows = list(csv.reader(StringIO(result)))
    expected = [['created_date', 'status', 'subtotal', 'delivery_fee', 'discount', 'total']]
    for offset in range(10):
        day = (FIRST + timedelta(days=offset)).isoformat()
        for status, count in zip(HISTORY, (250, 240), strict=True):
            expected.extend([[day, status, '42000', '0', '0', '42000']] * count)
    return rows == expected


def query_plans(run):
    """Explain the exact production SELECTs and their bindings outside the timer."""
    plans = []
    transaction = order_queries.transaction

    class ExplainConnection:
        def __init__(self, connection):
            self.connection = connection

        def create_function(self, *args, **kwargs):
            self.connection.create_function(*args, **kwargs)

        def execute(self, sql, params=()):
            details = self.connection.execute('EXPLAIN QUERY PLAN ' + sql, params)
            plans.append('; '.join(row[3] for row in details))
            return self.connection.execute(sql, params)

    @contextmanager
    def explain_transaction(*args, **kwargs):
        with transaction(*args, **kwargs) as connection:
            yield ExplainConnection(connection)

    with patch.object(order_queries, 'transaction', explain_transaction):
        run()
    return tuple(plans)


def print_plans(label, *runs):
    plans = tuple(dict.fromkeys(query_plans(run) for run in runs))
    formatted = (' '.join(f'SELECT {i} [{detail}]' for i, detail in enumerate(plan, start=1))
                 for plan in plans)
    print(f'Plan | {label}: ' + ' / '.join(formatted))


def run_mixed(path, *, ready_lock_expected=sqlite3.SQLITE_BUSY):
    print('Mixed fixture | 10,000 orders | Bogotá 2025-01-01 to 2025-01-10 | warmup=1, runs=25')

    def lane(status, search=''):
        return order_page(path, FIRST, LAST, statuses=(status,), search=search,
                          size=PAGE_SIZE, active_board=True)

    lanes = tuple(partial(lane, status) for status in ACTIVE_STATES)
    lane_ids = (range(1, 121, 10),
                (5001, 5011, 5021, 5031, 5041, 5002, 5012, 5022, 5032, 5042, 5003, 5013),
                (5051, 5061, 5071, 5081, 5091, 5052, 5062, 5072, 5082, 5092, 5053, 5063))
    hit = partial(lane, 'EN_ESPERA', '#000123')
    miss = partial(lane, 'EN_ESPERA', 'No such synthetic name')

    def history(page):
        return order_page(path, FIRST, LAST, statuses=HISTORY, offset=(page - 1) * PAGE_SIZE, size=PAGE_SIZE)

    history_first, history_deep = partial(history, 1), partial(history, 400)
    attention = partial(attention_orders, path, datetime(2025, 1, 10, 18, tzinfo=timezone.utc), 30)
    first_attention_ids = (1, 11, 21, 31, 41)
    service = Analytics(path)
    previous = LAST - timedelta(days=1)

    def narrow_reports(days):
        return tuple(service.report(day, day) for day in days)

    measure('Mixed | Active first page (three lanes)', lambda: tuple(run() for run in lanes),
            lambda result: result is not None and len(result) == 3
            and all(page_matches(page, ids, True) for page, ids in zip(result, lane_ids, strict=True)))
    measure('Mixed | Active ID hit', hit, lambda result: page_matches(result, (123,), False))
    measure('Mixed | Active name miss', miss, lambda result: result == ([], False))
    measure('Mixed | History page 1', history_first,
            lambda result: page_matches(result, range(10000, 9880, -10), True))
    measure('Mixed | History page 400', history_deep,
            lambda result: page_matches(result, range(6211, 6091, -10), True))
    measure('Mixed | Overdue attention (exact total + first 5 of 5000)', attention,
            lambda result: result is not None and result[1] == 5000
            and tuple(row['id'] for row in result[0]) == first_attention_ids
            and not any(row['pending'] for row in result[0]))
    measure('Mixed | Ready initialize', partial(ready_initialize, path), lambda result: result is True)
    outcome = 'success' if ready_lock_expected is True else 'SQLITE_BUSY'
    measure(f'Mixed | Ready initialize under writer lock ({outcome}, timeout={LOCK_TIMEOUT_MS} ms)',
            partial(writer_lock_probe, path), lambda result: result == ready_lock_expected)
    for days, label in (((LAST,), 'comparison off, 1 report'),
                        ((LAST, previous), 'comparison on, 2 reports')):
        measure(f'Mixed | Statistics narrow range ({label})', partial(narrow_reports, days),
                lambda result: result is not None and len(result) == len(days)
                and all(report_matches(report, day) for report, day in zip(result, days, strict=True)))
    measure('Mixed | History CSV (4900 rows)', partial(service.orders_csv, FIRST, LAST, statuses=HISTORY), csv_matches)

    print_plans('Active first page (each lane)', *lanes)
    print_plans('Active ID hit', hit)
    print_plans('Active name miss', miss)
    print_plans('History page 1', history_first)
    print_plans('History page 400', history_deep)
    print_plans('Overdue attention (exact total + first 5)', attention)


def main(ready_lock_expected=sqlite3.SQLITE_BUSY):
    run_legacy()
    with TemporaryDirectory(prefix='pollosmart-mixed-') as directory:
        path = Path(directory) / 'benchmark.sqlite3'
        seed_mixed(path)
        run_mixed(path, ready_lock_expected=ready_lock_expected)
    run_migration()


if __name__ == '__main__':
    main()
