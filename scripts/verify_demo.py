"""Verifica el panel contra una base de demostración FICTICIA, recalculando las cifras por separado.

Uso:
    python -m scripts.verify_demo --db data/pollosmart-demo.sqlite3 [--start AAAA-MM-DD --end AAAA-MM-DD]

Recalcula ventas, costos, gastos, utilidad y margen con SQL propio (sin app.services.analytics) y los compara
con lo que muestra el panel. También revisa estados, pagos, paginación, búsqueda, alertas, CSV y tiempos.
Sale con código 1 si alguna comprobación falla.
"""
import argparse
import csv
import sqlite3
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.analytics import Analytics  # noqa: E402
from dashboard.order_queries import (ACTIVE_STATES, attention_orders, new_order_count,  # noqa: E402
                                     order_page)
from dashboard.views.reports import profit  # noqa: E402

BOGOTA = ZoneInfo('America/Bogota')
PRIVATE = ('id', 'customer', 'phone', 'address', 'notes', 'name', 'reason')


def local_day(stamp):
    return datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S').replace(tzinfo=UTC).astimezone(BOGOTA).date()


def recompute(path, start, end):
    """Independent month figures straight from the tables (formulas from README «Finanzas e historial»)."""
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    inside = lambda day: start <= day <= end  # noqa: E731
    sales = cost = orders = 0
    by_category = Counter()
    for order_id, subtotal, fee, discount, done in db.execute('''
            SELECT o.id, o.subtotal, o.delivery_fee, o.discount,
                   (SELECT max(changed_at) FROM order_history WHERE order_id = o.id AND new_status = 'COMPLETADO')
            FROM orders o WHERE o.status = 'COMPLETADO' '''):
        if done is None or not inside(local_day(done)):
            continue
        orders += 1
        sales += max(0, subtotal + fee - discount)
        for quantity, unit_cost, unit_price, category in db.execute('''
                SELECT i.quantity, i.unit_cost, i.unit_price, p.category FROM order_items i
                JOIN products p ON p.id = i.product_id WHERE i.order_id = ?''', (order_id,)):
            cost += quantity * unit_cost
            by_category[category] += quantity * unit_price
    expenses = sum(amount for day, amount in db.execute('SELECT date, amount FROM expenses')
                   if inside(date.fromisoformat(day)))
    losses = sum(incurred for stamp, incurred, discarded in db.execute('''
            SELECT x.cancelled_at, x.incurred_cost, EXISTS (SELECT 1 FROM order_history h WHERE h.order_id = x.order_id
                   AND h.old_status = 'BORRADOR' AND h.new_status = 'CANCELADO') FROM cancellations x''')
                 if inside(local_day(stamp)) and not discarded)
    received = sum(amount for stamp, amount in db.execute(
        "SELECT created_at, amount FROM payments WHERE status = 'RECIBIDO'") if inside(local_day(stamp)))
    outstanding = 0
    for order_id, total, created, status in db.execute(
            "SELECT id, total, created_at, payment_status FROM orders WHERE status NOT IN ('BORRADOR', 'CANCELADO')"):
        if status not in ('PENDIENTE', 'PARCIAL'):
            continue
        confirmed = db.execute("""SELECT min(changed_at) FROM order_history WHERE order_id = ?
                                  AND new_status = 'EN_ESPERA' AND old_status IS NOT NULL""", (order_id,)).fetchone()[0]
        paid = db.execute("SELECT coalesce(sum(amount), 0) FROM payments WHERE order_id = ? AND status = 'RECIBIDO'",
                          (order_id,)).fetchone()[0]
        if inside(local_day(confirmed or created)):
            outstanding += max(0, total - paid)
    db.close()
    gross = sales - cost
    net = gross - expenses - losses
    return dict(completed_orders=orders, completed_sales=sales, product_cost=cost, operating_expenses=expenses,
                cancellation_costs=losses, payments_received=received, gross=gross, net=net,
                margin=f'{net / sales:.1%}' if sales else '—', by_category=dict(by_category),
                collections_due=outstanding)


def panel(path, start, end):
    """The figures exactly as the dashboard derives them."""
    report = Analytics(path).report(start, end)
    gross, net = profit(report)
    totals = report['totals']
    sales = totals['completed_sales']
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        category = dict(db.execute('SELECT id, category FROM products'))
    by_category = Counter()
    for product_id, metrics in report['by_product'].items():
        by_category[category[product_id]] += metrics['item_sales']
    return dict(**{k: totals[k] for k in ('completed_orders', 'completed_sales', 'product_cost', 'operating_expenses',
                                           'cancellation_costs', 'payments_received')},
                gross=gross, net=net, margin=f'{net / sales:.1%}' if net is not None and sales else '—',
                by_category=dict(by_category), collections_due=Analytics(path).collections(start, end)['due']), report


class Checks:
    def __init__(self):
        self.failed = []

    def __call__(self, ok, label, detail=''):
        print(f"{'OK ' if ok else 'ERR'} {label}{': ' + str(detail) if detail else ''}")
        if not ok:
            self.failed.append(label)
        return ok


def timed(function, *args, repeat=5, **kwargs):
    durations = []
    for _ in range(repeat):
        begin = perf_counter()
        result = function(*args, **kwargs)
        durations.append((perf_counter() - begin) * 1000)
    return result, sorted(durations)[len(durations) // 2]


def verify(path, start=None, end=None, *, now=None):
    path = Path(path)
    check = Checks()
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        first, last = db.execute("SELECT min(date), max(date) FROM expenses").fetchone()
        states = dict(db.execute('SELECT status, count(*) FROM orders GROUP BY status'))
        methods = set(db.execute("SELECT DISTINCT payment_method FROM orders WHERE status <> 'BORRADOR'"))
        pay = dict(db.execute("SELECT payment_status, count(*) FROM orders WHERE status = 'COMPLETADO' GROUP BY 1"))
        names = [row[0] for row in db.execute('SELECT name FROM customers')]
        repeat = db.execute('''SELECT count(*) FROM (SELECT customer_id FROM orders WHERE status <> 'BORRADOR'
                               GROUP BY customer_id HAVING count(*) > 1)''').fetchone()[0]
        sold_out = db.execute('SELECT count(*) FROM products WHERE available = 0').fetchone()[0]
        unsent = db.execute('SELECT count(*) FROM telegram_outbox WHERE sent_at IS NULL').fetchone()[0]
        placed = [local_day(row[0]) for row in db.execute("""SELECT changed_at FROM order_history
                  WHERE new_status = 'EN_ESPERA' AND old_status = 'BORRADOR'""")]
        hours = Counter(datetime.strptime(row[0], '%Y-%m-%d %H:%M:%S').replace(tzinfo=UTC).astimezone(BOGOTA).hour
                        for row in db.execute("""SELECT changed_at FROM order_history
                                                 WHERE new_status = 'EN_ESPERA' AND old_status = 'BORRADOR'"""))
    start = start or date.fromisoformat(first)
    end = end or date.fromisoformat(last)
    now = now or datetime.combine(end, datetime.min.time(), BOGOTA) + timedelta(hours=21, minutes=30)
    if now.date() == datetime.now(BOGOTA).date():
        now = datetime.now(BOGOTA)

    print(f'Base: {path} · período {start} a {end}')
    check(all(n.startswith('FICTICIO') for n in names), 'Clientes marcados como FICTICIO', len(names))
    check(unsent == 0, 'Avisos de Telegram marcados como enviados (no escriben a nadie)')
    check({'BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO', 'CANCELADO'} <= set(states),
          'Todos los estados presentes', states)
    check({('efectivo',), ('transferencia',)} <= methods, 'Efectivo y transferencia')
    check(pay.get('PAGADO', 0) and pay.get('PENDIENTE', 0), 'Pagos recibidos y pendientes en completados', pay)
    check(repeat >= 5, 'Clientes que repiten', repeat)
    check(sold_out >= 1, 'Algún producto agotado', sold_out)
    per_day = Counter(placed)
    weekend = [per_day[d] for d in per_day if d.weekday() >= 4]
    weekday = [per_day[d] for d in per_day if d.weekday() < 4]
    check(weekend and weekday and sum(weekend) / len(weekend) > sum(weekday) / len(weekday),
          'Más pedidos en fin de semana', f'{sum(weekend) / max(len(weekend), 1):.1f} vs '
                                          f'{sum(weekday) / max(len(weekday), 1):.1f} por día')
    peak = sum(hours[h] for h in (12, 13, 19, 20))
    check(peak > sum(hours.values()) * 0.4, 'Horas pico (12-13 y 19-20) concentran la demanda',
          f'{peak}/{sum(hours.values())}')

    expected = recompute(path, start, end)
    shown, report = panel(path, start, end)
    for key in expected:
        check(expected[key] == shown[key], f'Panel = recálculo · {key}',
              f'{shown[key]:,}' if isinstance(shown[key], int) else shown[key])

    # Historial: paginación completa sin duplicados ni huecos, y búsqueda sin tildes.
    history = ('COMPLETADO', 'CANCELADO')
    seen, offset, pages = [], 0, 0
    while True:
        rows, more = order_page(path, start, end, statuses=history, offset=offset, size=40)
        seen += [row['id'] for row in rows]
        pages += 1
        offset += 40
        if not more:
            break
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        bounds = (datetime.combine(start, datetime.min.time(), BOGOTA).astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S'),
                  datetime.combine(end + timedelta(days=1), datetime.min.time(), BOGOTA).astimezone(UTC)
                  .strftime('%Y-%m-%d %H:%M:%S'))
        listed = db.execute('''SELECT count(*) FROM orders WHERE status IN (?, ?)
                               AND created_at >= ? AND created_at < ?''', (*history, *bounds)).fetchone()[0]
        some = db.execute("SELECT customer_name FROM orders WHERE status = 'COMPLETADO' LIMIT 1").fetchone()[0]
        by_name = db.execute("SELECT count(*) FROM orders WHERE status IN (?, ?) AND customer_name = ? "
                             "AND created_at >= ? AND created_at < ?", (*history, some, *bounds)).fetchone()[0]
    check(len(seen) == len(set(seen)) == listed, 'Paginación del historial completa y sin duplicados',
          f'{listed} pedidos en {pages} páginas')
    folded = some.lower().replace('i', 'í', 1)  # Accented and lowercase: search must ignore both.
    found, _ = order_page(path, start, end, statuses=history, search=folded, size=1000)
    check(all(row['display_name'] == some or row['display_name'].startswith(some) for row in found)
          and len([r for r in found if r['display_name'] == some]) == by_name,
          'Búsqueda por nombre sin tildes', f'«{folded}» → {len(found)}')

    flagged, total = attention_orders(path, now, 15, size=100)
    fresh = new_order_count(path, now, 15)
    check(total >= 1 and fresh >= 1, 'Alertas: pedidos demorados o con solicitud, y nuevos',
          f'atención={total}, nuevos={fresh}')

    orders_csv = Analytics(path).orders_csv(start, end)
    header = next(csv.reader(StringIO(orders_csv)))
    check(not any(word in column for column in header for word in PRIVATE), 'CSV de pedidos sin datos personales',
          header)
    check('FICTICIO' not in orders_csv and 'FICTICIO' not in Analytics(path).aggregate_csv(start, end),
          'CSV sin nombres, direcciones ni notas')

    _, report_ms = timed(Analytics(path).report, start, end)
    _, page_ms = timed(order_page, path, start, end, statuses=history, size=40)
    _, board_ms = timed(order_page, path, end, end, statuses=ACTIVE_STATES, size=12, active_board=True)
    _, attention_ms = timed(attention_orders, path, now, 15)
    print(f'Tiempos (mediana): reporte del mes {report_ms:.0f} ms · página de historial {page_ms:.0f} ms · '
          f'tablero {board_ms:.0f} ms · cola de atención {attention_ms:.0f} ms')
    check(report_ms < 2000 and page_ms < 500 and board_ms < 500, 'Tiempos aceptables (< 2 s reporte, < 0,5 s listados)')
    print(f"Resultado: {'todo correcto' if not check.failed else f'{len(check.failed)} fallas'}")
    return check.failed, expected, shown


def main(argv=None):
    parser = argparse.ArgumentParser(description='Verifica el panel contra una base de demostración.')
    parser.add_argument('--db', required=True)
    parser.add_argument('--start', type=date.fromisoformat)
    parser.add_argument('--end', type=date.fromisoformat)
    args = parser.parse_args(argv)
    if not Path(args.db).exists():
        raise SystemExit(f'No existe {args.db}. Creala con scripts/seed_demo.py.')
    failed, _, _ = verify(args.db, args.start, args.end)
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
