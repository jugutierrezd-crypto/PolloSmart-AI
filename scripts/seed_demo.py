"""Crea una base de demostración FICTICIA con un mes de pedidos, usando los servicios del proyecto.

Uso:
    python -m scripts.seed_demo --db data/pollosmart-demo.sqlite3 [--days 30] [--seed 2026] [--end AAAA-MM-DD]

- Se niega a escribir en data/pollosmart.sqlite3 (la base real) y en bases que no sean de demostración.
- Todo dato de persona lleva «FICTICIO»; teléfonos y direcciones son inválidos a propósito (0000000…, Calle 0).
- Los IDs de Telegram son sintéticos: los avisos de la cola quedan marcados como enviados para que un bot
  conectado por error a esta base no escriba a nadie. Nunca inicies el bot con esta base.
- Repetible: la misma semilla, los mismos parámetros y la misma --end (o la misma hora, si --end es hoy)
  dan los mismos pedidos, montos, estados y horas. Solo cambian las claves internas aleatorias del borrador.
- Las cantidades (pedidos por día, gastos) son parámetros de demostración, no cifras del negocio.

Los pedidos se crean con CustomerOrders (como el bot) y avanzan con Restaurant (como el panel); después
se corren sus marcas de tiempo al día y hora simulados.
"""
import argparse
import random
import sqlite3
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database.sqlite import initialize, transaction  # noqa: E402
from app.services.catalog import Catalog  # noqa: E402
from app.services.customer_orders import CustomerOrders  # noqa: E402
from app.services.restaurant import Restaurant  # noqa: E402

BOGOTA = ZoneInfo('America/Bogota')
REAL_DB = (ROOT / 'data' / 'pollosmart.sqlite3').resolve()
MARK = 'FICTICIO'
TELEGRAM_BASE = 990_000_000
# Demand shape (relative weights), not business figures: lunch and dinner peaks.
HOURS = {11: 2, 12: 8, 13: 9, 14: 5, 15: 2, 16: 2, 17: 3, 18: 7, 19: 10, 20: 9, 21: 5}
# Relative popularity by SKU of the default menu.
POPULARITY = {'whole': 10, 'half': 9, 'quarter': 6, 'family-combo': 5, 'fries': 7, 'soda-small': 6,
              'soda-family': 4, 'arepas': 4, 'rice': 3}
SOLD_OUT_SKU = 'rice'
# Order outcome shares for finished days: (outcome, cumulative probability).
OUTCOMES = (('cancel_waiting_customer', 0.04), ('cancel_waiting_admin', 0.06), ('request_approved', 0.08),
            ('request_rejected', 0.10), ('completed', 1.0))

# Realistic profile: day-of-week multipliers (Mon=0 .. Sun=6) relative to weekday_orders.
DOW_FACTOR = (0.78, 0.84, 0.92, 1.00, 1.42, 1.72, 1.55)
# Monthly seasonal multiplier (Jan=1 .. Dec=12).
MONTH_FACTOR = {1: 0.92, 2: 0.90, 3: 0.96, 4: 0.98, 5: 1.02, 6: 1.05,
                7: 1.06, 8: 1.00, 9: 0.98, 10: 1.03, 11: 1.08, 12: 1.18}
PAYDAYS = {1, 2, 15, 16, 30, 31}

# Behavioral archetypes for unsupervised segmentation (PCA + K-Means) and co-occurrence patterns.
ARCHETYPES = (
    {
        'name': 'weekday_lunch_regular',
        'share': 0.25,
        'weekday_weight': 4.8,
        'weekend_weight': 0.9,
        'transfer_prob': 0.20,
        'hours': {11: 4, 12: 12, 13: 12, 14: 6, 15: 1},
        'baskets': (
            (('half', 1), ('arepas', 1), ('soda-small', 1)),
            (('quarter', 1), ('fries', 1), ('soda-small', 1)),
            (('half', 1), ('fries', 1)),
            (('quarter', 2), ('arepas', 1)),
        ),
    },
    {
        'name': 'weekend_family_high_ticket',
        'share': 0.20,
        'weekday_weight': 0.7,
        'weekend_weight': 4.6,
        'transfer_prob': 0.78,
        'hours': {12: 7, 13: 9, 14: 5, 18: 7, 19: 11, 20: 9},
        'baskets': (
            (('family-combo', 1), ('soda-family', 1), ('fries', 2)),
            (('whole', 2), ('soda-family', 1), ('arepas', 2)),
            (('family-combo', 1), ('whole', 1), ('fries', 1)),
            (('whole', 2), ('fries', 2), ('soda-family', 1)),
        ),
    },
    {
        'name': 'night_transfer_repeater',
        'share': 0.25,
        'weekday_weight': 2.4,
        'weekend_weight': 2.6,
        'transfer_prob': 0.88,
        'hours': {18: 6, 19: 12, 20: 12, 21: 8},
        'baskets': (
            (('whole', 1), ('fries', 1), ('soda-small', 2)),
            (('half', 2), ('fries', 1), ('soda-small', 1)),
            (('whole', 1), ('arepas', 2), ('soda-small', 1)),
            (('half', 1), ('fries', 2), ('soda-small', 1)),
        ),
    },
    {
        'name': 'occasional_cash',
        'share': 0.30,
        'weekday_weight': 0.6,
        'weekend_weight': 0.7,
        'transfer_prob': 0.12,
        'hours': {12: 4, 13: 5, 15: 3, 16: 3, 17: 4, 18: 5, 19: 5, 20: 3},
        'baskets': (
            (('quarter', 1),),
            (('half', 1),),
            (('quarter', 1), ('arepas', 1)),
            (('half', 1), ('soda-small', 1)),
        ),
    },
)


def assign_archetypes(customer_ids):
    """Assign each customer deterministically to one behavioral archetype."""
    total = len(customer_ids)
    assigned = {}
    idx = 0
    for pos, archetype in enumerate(ARCHETYPES):
        count = total - idx if pos == len(ARCHETYPES) - 1 else max(1, round(total * archetype['share']))
        for customer in customer_ids[idx:idx + count]:
            assigned[customer] = archetype
        idx += count
    return assigned


def realistic_day_count(day, offset, total_days, weekday_orders, weekend_orders, rng):
    """Daily order count with growth trend, weekday/weekend seasonality, payday bump and noise."""
    if weekday_orders == 0 and weekend_orders == 0:
        return 0
    progress = offset / max(total_days - 1, 1)
    trend = 0.86 + 0.28 * progress  # Gradual ~32% growth across the simulated period.
    dow = DOW_FACTOR[day.weekday()]
    if day.weekday() >= 4 and weekday_orders > 0 and weekend_orders > 0:
        # Honor the configured weekend/weekday ratio while keeping Fri/Sat/Sun distinct.
        ratio = weekend_orders / weekday_orders
        dow = ratio * (dow / 1.56)
    base = weekday_orders if weekday_orders > 0 else weekend_orders * 0.6
    seasonal = MONTH_FACTOR[day.month] * (1.14 if day.day in PAYDAYS else 1.0)
    expected = base * dow * trend * seasonal
    noise = max(0.65, min(1.38, rng.gauss(1.0, 0.13)))
    return max(1, int(round(expected * noise)))


class Refused(SystemExit):
    pass


def letters(number):
    """1 → A, 27 → AA: customer names must be letters only."""
    out = ''
    while number:
        number, rest = divmod(number - 1, 26)
        out = chr(65 + rest) + out
    return out


def utc(moment):
    return moment.astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S')


def check_target(path, replace):
    path = Path(path)
    if path.resolve() == REAL_DB or path.name == 'pollosmart.sqlite3':
        raise Refused('Me niego: esa es la base real (data/pollosmart.sqlite3). Elegí otra ruta, '
                      'por ejemplo data/pollosmart-demo.sqlite3.')
    if not path.exists():
        return
    try:
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
            names = [row[0] for row in db.execute('SELECT name FROM customers')]
    except sqlite3.Error:
        raise Refused(f'{path} existe y no parece una base de PolloSmart. No la toco.') from None
    if any(not name.startswith(MARK) for name in names):
        raise Refused(f'{path} tiene datos que no son ficticios. No la toco.')
    if not replace:
        raise Refused(f'{path} ya existe. Usá --replace para recrear la base de demostración.')
    for suffix in ('', '-wal', '-shm'):
        Path(f'{path}{suffix}').unlink(missing_ok=True)


class Demo:
    def __init__(self, path, rng, *, delivery_fee):
        self.path, self.rng = Path(path), rng
        self.restaurant = Restaurant(path)
        self.orders = CustomerOrders(self.restaurant, delivery_fee)
        products = self.restaurant.available_products()
        self.products = [p for p in products if p['sku'] in POPULARITY]
        self.by_sku = {p['sku']: p for p in self.products}
        self.weights = [POPULARITY[p['sku']] for p in self.products]
        self.created = {'orders': 0}

    # --- people ---------------------------------------------------------
    def details(self, number, method):
        notes = f'{MARK}: sin cebolla' if self.rng.random() < 0.15 else ''
        return (f'{MARK} Cliente {letters(number)}', f'0000000{number:03d}',
                f'{MARK} Calle 0 # 0-{number:02d}', notes, method)

    # --- orders through the services -------------------------------------
    def place(self, customer, method, basket=None):
        telegram_id = TELEGRAM_BASE + customer
        draft = self.orders.draft(telegram_id, create=True)
        if basket is not None:
            for sku, qty in basket:
                product = self.by_sku.get(sku)
                if product is not None:
                    self.orders.item(telegram_id, draft['id'], product['id'], qty, 'add')
        else:
            lines = self.rng.choices(self.products, self.weights, k=self.rng.choice((1, 1, 2, 2, 3)))
            for product in {p['id']: p for p in lines}.values():
                self.orders.item(telegram_id, draft['id'], product['id'], self.rng.choice((1, 1, 1, 2, 3)), 'add')
        summary = self.orders.draft(telegram_id)
        key = f'{self.rng.getrandbits(128):032x}'
        order = self.orders.confirm(telegram_id, summary['id'], key, summary, self.details(customer, method))
        self.created['orders'] += 1
        return order

    def pay(self, order, method, amount, when, events):
        payment = self.restaurant.register_payment(order['id'], method, amount)
        events.append(('payment', payment, when))

    def run(self, order, customer, method, placed, outcome):
        """Advance one confirmed order to its outcome; collect each event's simulated time."""
        rng, service, order_id = self.rng, self.restaurant, order['id']
        telegram_id = TELEGRAM_BASE + customer
        steps = [placed - timedelta(minutes=rng.randint(2, 6)), placed]  # BORRADOR, EN_ESPERA.
        events = []
        clock = placed
        total = order['total']
        paid = 0
        transfer_paid = method == 'transferencia' and rng.random() < 0.85
        if transfer_paid:
            amount = total if rng.random() < 0.9 else total // 2  # Some partial transfers.
            self.pay(order, method, amount, placed + timedelta(minutes=rng.randint(3, 12)), events)
            paid = amount

        def advance(status, low, high):
            nonlocal clock
            clock += timedelta(minutes=rng.randint(low, high))
            service.update_status(order_id, status, actor='administrador')
            steps.append(clock)

        if outcome == 'cancel_waiting_customer':
            clock += timedelta(minutes=rng.randint(2, 10))
            if paid:  # A customer can cancel only without refunds; the admin records it instead.
                service.cancel_order(order_id, f'{MARK}: el cliente se arrepintió', 'administrador', refunded=paid)
            else:
                self.orders.cancel(telegram_id, order_id, f'{MARK}: me equivoqué de pedido')
            steps.append(clock)
            events.append(('cancellation', order_id, clock))
        elif outcome == 'cancel_waiting_admin':
            clock += timedelta(minutes=rng.randint(5, 15))
            service.cancel_order(order_id, f'{MARK}: sin domiciliario disponible', 'administrador', refunded=paid)
            steps.append(clock)
            events.append(('cancellation', order_id, clock))
        elif outcome in ('request_approved', 'request_rejected', 'request_pending'):
            advance('EN_PROCESO', 3, 12)
            clock += timedelta(minutes=rng.randint(2, 8))
            self.orders.cancel(telegram_id, order_id, f'{MARK}: ya no lo necesito')
            events.append(('request', order_id, clock))
            if outcome == 'request_pending':
                return self.stamp(order_id, steps, events)
            clock += timedelta(minutes=rng.randint(2, 8))
            if outcome == 'request_approved':
                cost = sum(i['quantity'] * p['cost'] for i in order['items']
                           for p in self.products if p['id'] == i['product_id']) // 2
                service.resolve_cancellation_request(order_id, approve=True, incurred_cost=cost, refunded=paid)
                steps.append(clock)
                events.append(('cancellation', order_id, clock))
                events.append(('resolved', order_id, clock))
                return self.stamp(order_id, steps, events)
            service.resolve_cancellation_request(order_id, approve=False)
            events.append(('rejected', order_id, clock))
            outcome = 'completed'
        if outcome == 'completed' or outcome in ('EN_PROCESO', 'ENVIADO'):
            if len(steps) == 2:  # Not yet accepted (a rejected request already moved it).
                advance('EN_PROCESO', 3, 15)
            if outcome != 'EN_PROCESO':
                advance('ENVIADO', 15, 30)
            if outcome == 'completed':
                advance('COMPLETADO', 15, 35)
                due = total - paid
                if due and (method == 'efectivo' and rng.random() < 0.95 or paid):
                    self.pay(order, method, due, clock, events)
        return self.stamp(order_id, steps, events)

    def stamp(self, order_id, steps, events):
        """Move the services' CURRENT_TIMESTAMP values to the simulated times (same order of events)."""
        with transaction(self.path) as db:
            history = [row[0] for row in db.execute('SELECT id FROM order_history WHERE order_id = ? ORDER BY id',
                                                    (order_id,))]
            assert len(history) == len(steps), (order_id, len(history), len(steps))
            for row_id, moment in zip(history, steps):
                db.execute('UPDATE order_history SET changed_at = ? WHERE id = ?', (utc(moment), row_id))
            db.execute('UPDATE orders SET created_at = ? WHERE id = ?', (utc(steps[0]), order_id))
            for kind, ref, moment in events:
                if kind == 'payment':
                    db.execute('UPDATE payments SET created_at = ? WHERE id = ?', (utc(moment), ref))
                elif kind == 'cancellation':
                    db.execute('UPDATE cancellations SET cancelled_at = ? WHERE order_id = ?', (utc(moment), ref))
                elif kind == 'request':
                    db.execute('UPDATE cancellation_requests SET requested_at = ? WHERE order_id = ?',
                               (utc(moment), ref))
                elif kind == 'resolved':
                    db.execute('UPDATE cancellation_requests SET resolved_at = ? WHERE order_id = ?',
                               (utc(moment), ref))
                elif kind == 'rejected':
                    db.execute('UPDATE cancellation_requests SET rejected_at = ? WHERE order_id = ?',
                               (utc(moment), ref))
            last = steps[-1]
            # Synthetic chats: mark notices as already sent so no real Telegram user is contacted.
            db.execute('''UPDATE telegram_outbox SET created_at = ?, sent_at = ?, attempts = 1
                          WHERE order_id = ?''', (utc(last), int(last.timestamp()), order_id))


def seed(path, *, days=30, seed_value=2026, end=None, now=None, weekday_orders=18, weekend_orders=32,
         customers=40, active=7, drafts=3, daily_expense=120_000, monthly_rent=1_500_000, delivery_fee=5000,
         replace=False, profile='standard'):
    """Create the demo database; return a short summary. `now` is the simulated current time (Bogotá)."""
    if days < 1 or weekday_orders < 0 or weekend_orders < 0 or customers < drafts + 1:
        raise ValueError('Parámetros inválidos: días ≥ 1, pedidos ≥ 0 y más clientes que borradores.')
    if profile not in ('standard', 'realistic'):
        raise ValueError("Perfil inválido: usá 'standard' o 'realistic'.")
    check_target(path, replace)
    real_now = datetime.now(BOGOTA)
    end = end or real_now.date()
    if now is None:
        now = real_now if end == real_now.date() else datetime.combine(end, time(21, 30), BOGOTA)
    rng = random.Random(seed_value)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    initialize(path)
    demo = Demo(path, rng, delivery_fee=delivery_fee)
    pool = list(range(1, customers + 1))
    buyers = pool[drafts:]
    loyalty = [1 / n ** 0.9 for n in pool]  # A few customers repeat often.
    archetypes = assign_archetypes(buyers) if profile == 'realistic' else {}
    start = end - timedelta(days=days - 1)

    for offset in range(days):
        day = start + timedelta(days=offset)
        is_weekend = day.weekday() >= 4  # Friday to Sunday.
        if profile == 'realistic':
            count = realistic_day_count(day, offset, days, weekday_orders, weekend_orders, rng)
            weights = [archetypes[c]['weekend_weight' if is_weekend else 'weekday_weight'] for c in buyers]
            planned = []
            for _ in range(count):
                customer = rng.choices(buyers, weights)[0]
                arch = archetypes[customer]
                hour = rng.choices(list(arch['hours']), list(arch['hours'].values()))[0]
                placed = datetime.combine(day, time(hour, rng.randint(0, 59)), BOGOTA)
                planned.append((placed, customer, arch))
            planned.sort(key=lambda item: item[0])
            for placed, customer, arch in planned:
                if placed > now - timedelta(hours=3):
                    continue  # The current shift is filled below with orders in progress.
                method = 'transferencia' if rng.random() < arch['transfer_prob'] else 'efectivo'
                basket = list(rng.choice(arch['baskets']))
                if rng.random() < 0.15:  # Occasional extra side item for natural variance.
                    basket.append((rng.choice(('fries', 'arepas', 'soda-small')), 1))
                roll = rng.random()
                outcome = next(name for name, limit in OUTCOMES if roll <= limit)
                demo.run(demo.place(customer, method, basket=basket), customer, method, placed, outcome)
        else:
            count = weekend_orders if is_weekend else weekday_orders
            moments = sorted(datetime.combine(day, time(hour, rng.randint(0, 59)), BOGOTA)
                             for hour in rng.choices(list(HOURS), list(HOURS.values()), k=count))
            for placed in moments:
                if placed > now - timedelta(hours=3):
                    continue  # The current shift is filled below with orders in progress.
                customer = rng.choices(buyers, loyalty[drafts:])[0]
                method = 'efectivo' if rng.random() < 0.6 else 'transferencia'
                roll = rng.random()
                outcome = next(name for name, limit in OUTCOMES if roll <= limit)
                demo.run(demo.place(customer, method), customer, method, placed, outcome)
        if day.day == 1:
            demo.restaurant.register_expense(day.isoformat(), 'Arriendo', f'{MARK}: arriendo del local', monthly_rent)
        demo.restaurant.register_expense(day.isoformat(), 'Insumos', f'{MARK}: compra de insumos del día',
                                         int(daily_expense * rng.uniform(0.8, 1.2)))

    # Current shift: every active state, a new and a delayed order, and a pending cancellation request.
    shift = [(4, 'EN_ESPERA'), (9, 'EN_ESPERA'), (35, 'EN_ESPERA'), (50, 'EN_PROCESO'), (65, 'request_pending'),
             (80, 'ENVIADO'), (100, 'ENVIADO'), (120, 'EN_PROCESO'), (150, 'completed')][:max(active, 0)]
    for minutes, outcome in shift:
        customer = rng.choices(pool[drafts:], loyalty[drafts:])[0]
        method = 'efectivo' if rng.random() < 0.6 else 'transferencia'
        demo.run(demo.place(customer, method), customer, method, now - timedelta(minutes=minutes),
                 outcome if outcome != 'EN_ESPERA' else 'waiting')

    for customer in pool[:drafts]:  # Unconfirmed carts: drafts are not sales.
        telegram_id = TELEGRAM_BASE + customer
        draft = demo.orders.draft(telegram_id, create=True)
        demo.orders.item(telegram_id, draft['id'], demo.products[0]['id'], 1, 'add')
        moment = now - timedelta(minutes=rng.randint(1, 30))
        with transaction(path) as db:
            db.execute('UPDATE orders SET created_at = ? WHERE id = ?', (utc(moment), draft['id']))
            db.execute('UPDATE order_history SET changed_at = ? WHERE order_id = ?', (utc(moment), draft['id']))
            db.execute("UPDATE customers SET name = ? WHERE telegram_id = ?",
                       (f'{MARK} Cliente {letters(customer)}', telegram_id))

    # Every other transfer still unpaid got a (FICTICIO) receipt through the bot's service.
    with transaction(path, write=False) as db:
        unpaid = db.execute('''SELECT o.id, c.telegram_id FROM orders o JOIN customers c ON c.id = o.customer_id
                               WHERE o.payment_method = 'transferencia' AND o.status NOT IN ('BORRADOR', 'CANCELADO')
                                 AND o.payment_status IN ('PENDIENTE', 'PARCIAL') ORDER BY o.id''').fetchall()
    for order_id, telegram_id in unpaid[::2]:
        demo.orders.attach_receipt(telegram_id, f'{MARK}-archivo-{order_id}', f'{MARK}-{order_id}', 'foto', order_id)
    with transaction(path) as db:
        db.execute('''UPDATE payment_receipts SET received_at = (SELECT datetime(min(h.changed_at), '+15 minutes')
                      FROM order_history h WHERE h.order_id = payment_receipts.order_id
                        AND h.new_status = 'EN_ESPERA' AND h.old_status IS NOT NULL)''')

    sold_out = next(p for p in demo.products if p['sku'] == SOLD_OUT_SKU)
    Catalog(path).update_product(sold_out['id'], available=False)
    with transaction(path) as db:
        db.execute('''UPDATE customers SET registered_at = coalesce((SELECT min(o.created_at) FROM orders o
                      WHERE o.customer_id = customers.id), registered_at)''')
        states = dict(db.execute('SELECT status, count(*) FROM orders GROUP BY status').fetchall())
    return {'path': str(path), 'start': start.isoformat(), 'end': end.isoformat(), 'now': now.isoformat(),
            'orders': demo.created['orders'] + drafts, 'states': states, 'sold_out': sold_out['name'],
            'profile': profile}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Base de demostración FICTICIA de PolloSmart.')
    parser.add_argument('--db', required=True, help='Ruta de la base de demostración (nunca la real).')
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--seed', type=int, default=2026)
    parser.add_argument('--end', type=date.fromisoformat, help='Último día (AAAA-MM-DD). Por defecto, hoy.')
    parser.add_argument('--weekday-orders', type=int, default=18, help='Pedidos por día de lunes a jueves.')
    parser.add_argument('--weekend-orders', type=int, default=32, help='Pedidos por día de viernes a domingo.')
    parser.add_argument('--customers', type=int, default=40)
    parser.add_argument('--daily-expense', type=int, default=120_000, help='Gasto diario de insumos (COP).')
    parser.add_argument('--monthly-rent', type=int, default=1_500_000, help='Arriendo mensual (COP), el día 1 de cada mes.')
    parser.add_argument('--profile', choices=('standard', 'realistic'), default='standard',
                        help='Perfil de simulación: standard (plano) o realistic (tendencia, estacionalidad y segmentos ML).')
    parser.add_argument('--replace', action='store_true', help='Recrear una base de demostración existente.')
    args = parser.parse_args(argv)
    summary = seed(args.db, days=args.days, seed_value=args.seed, end=args.end, weekday_orders=args.weekday_orders,
                   weekend_orders=args.weekend_orders, customers=args.customers, daily_expense=args.daily_expense,
                   monthly_rent=args.monthly_rent, replace=args.replace, profile=args.profile)
    print(f"Base FICTICIA creada ({summary['profile']}): {summary['path']}")
    print(f"Período: {summary['start']} a {summary['end']} · pedidos: {summary['orders']} · "
          f"agotado: {summary['sold_out']}")
    print('Estados: ' + ', '.join(f'{k}={v}' for k, v in sorted(summary['states'].items())))


if __name__ == '__main__':
    main()
