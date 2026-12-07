"""Compare dashboard query latency on an isolated synthetic SQLite database.

Run from the checkout being measured: PYTHONPATH=. python /path/to/benchmark.py
"""
import sqlite3
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from zoneinfo import ZoneInfo

from app.database.sqlite import initialize
from app.services.analytics import Analytics
from dashboard.order_queries import order_page


def seed(path):
    initialize(path)
    now = datetime.now(timezone.utc)
    stamp = now.strftime('%Y-%m-%d %H:%M:%S')
    with sqlite3.connect(path) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute("INSERT INTO customers (id,name,telegram_id,phone,address) VALUES (1,'Synthetic',123,'000','Synthetic')")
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


def measure(label, run, validate):
    durations = []
    for n in range(26):
        start = perf_counter()
        result = run()
        elapsed = (perf_counter() - start) * 1_000
        assert validate(result), label
        if n:
            durations.append(elapsed)
    print(f'{label}: median={statistics.median(durations):.2f} ms p95={sorted(durations)[23]:.2f} ms')


def main():
    with TemporaryDirectory(prefix='pollosmart-synthetic-') as directory:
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


if __name__ == '__main__':
    main()
