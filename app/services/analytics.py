"""Deterministic reporting from the restaurant's existing SQLite records."""
import csv
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

from app.database.sqlite import transaction
from app.services.restaurant import Restaurant

_BOGOTA = ZoneInfo('America/Bogota')
COLLECTION_METHODS = {'efectivo': 'Efectivo', 'transferencia': 'Transferencia', 'MIXTO': 'Efectivo y transferencia',
                      'sin método': 'Sin método'}
_METRICS = ('completed_orders', 'completed_sales', 'product_cost', 'chicken_quarters',
            'payments_received', 'cancellation_costs', 'refunds', 'operating_expenses')
_ORDER_HEADER = ('created_date', 'status', 'subtotal', 'delivery_fee', 'discount', 'total')
_GUIDANCE = (
    'Ventas: pedidos enviados por fecha de envío; si falta el historial, se usa la fecha de creación.',
    'Los estados son los actuales de los pedidos creados en el período; no son una reconstrucción histórica.',
    'Los cobros recibidos se agrupan por fecha de pago; los costos de cancelación y reembolsos, '
    'por fecha de cancelación; los gastos, por su fecha registrada. No equivalen a ventas.',
    'Los costos y cuartos vendidos provienen de las líneas históricas. Sin líneas completas, '
    'estas cifras pueden estar subestimadas. El costo de cancelación registrado no se suma al costo de ventas.',
    'Registrá todos los pagos, gastos, costos de cancelación y reembolsos: un cero no confirma que no ocurrieran.',
)


def _date(value):
    if type(value) is date:
        return value.isoformat()
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError('Expected a date in YYYY-MM-DD format')
    return value


def _period(start_date, end_date):
    start = _date(start_date) if start_date is not None else None
    end = _date(end_date) if end_date is not None else None
    if start and end and start > end:
        raise ValueError('Start date must not be after end date')
    return start, end


def _includes(day, start, end):
    return (start is None or start <= day) and (end is None or day <= end)


def _local(timestamp):
    value = datetime.fromisoformat(timestamp)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_BOGOTA)


def _increment(bucket, **amounts):
    for key, amount in amounts.items():
        bucket[key] = bucket.get(key, 0) + amount


def _csv(header, rows):
    stream = StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue()


def profit(report):
    """(gross, estimated net) of a report; None where the records are not enough to say."""
    totals = report['totals']
    if report['completeness']['incomplete_order_items']:
        return None, None
    sales, cost = totals['completed_sales'], totals['product_cost']
    expenses, losses = totals['operating_expenses'], totals['cancellation_costs']
    gross = sales - cost if totals['completed_orders'] else None
    net = sales - cost - expenses - losses if totals['completed_orders'] or expenses or losses else None
    return gross, net


def cancellation_rate(report):
    """Cancelled orders over the non-draft orders created in the period, or None without orders."""
    count = sum(value for status, value in report['by_state'].items() if status != 'BORRADOR')
    return report['by_state'].get('CANCELADO', 0) / count if count else None


def ranked_products(report, limit=10, *, margin=False):
    """(product_id, figures) pairs, best first: by units sold or by gross margin."""
    def value(item):
        return item['item_sales'] - item['product_cost'] if margin else item['quantity']

    return sorted(report['by_product'].items(), key=lambda item: (-value(item[1]), item[0]))[:limit]


def sales_by_category(report, categories):
    """Units, item sales and gross margin per product category (the catalog's current one)."""
    result, names = {}, {}
    for product_id, item in report['by_product'].items():
        category = str(categories.get(product_id) or 'Sin categoría').strip()
        name = names.setdefault(category.casefold(), category)
        _increment(result.setdefault(name, {}), quantity=item['quantity'], item_sales=item['item_sales'],
                   gross_margin=item['item_sales'] - item['product_cost'])
    return dict(sorted(result.items(), key=lambda pair: (-pair[1]['item_sales'], pair[0])))


def previous_period(start, end):
    """The period of equal length right before [start, end], or None if it leaves the calendar."""
    duration = (end - start).days + 1
    if start.toordinal() <= duration:
        return None
    return start - timedelta(days=duration), start - timedelta(days=1)


class Analytics:
    def __init__(self, path):
        self.path = Path(path)

    def register_expense(self, expense_date, category, description, amount):
        """Register an expense through the restaurant service; return its ID."""
        return Restaurant(self.path).register_expense(_date(expense_date), category, description, amount)

    def report(self, start_date=None, end_date=None):
        """Return totals and sorted breakdowns for inclusive Bogotá dates (ISO strings or dates).

        Dates and hours describe completed sales, except that daily totals also
        include cash/expense events on their own dates. State counts are based
        on order creation, using current states. Product keys are stable IDs;
        product sales are before order-level discounts and delivery charges.
        """
        start, end = _period(start_date, end_date)
        totals = dict.fromkeys(_METRICS, 0)
        by_date, by_hour, by_product, by_state, demand_by_hour = {}, {}, {}, {}, {}
        cancelled_value = 0
        cancellation_count = 0
        fallbacks = 0
        sales, sold_by_weekday_hour = {}, {}

        def add(day, **amounts):
            if day not in by_date:
                by_date[day] = dict.fromkeys(_METRICS, 0)
            _increment(by_date[day], **amounts)
            _increment(totals, **amounts)

        with transaction(self.path, write=False) as db:
            for row in db.execute('''SELECT o.id, o.status, o.created_at, o.subtotal, o.total,
                       (SELECT max(h.changed_at) FROM order_history h
                        WHERE h.order_id = o.id AND h.new_status = 'ENVIADO') AS completed_at,
                       (SELECT min(h.changed_at) FROM order_history h
                        WHERE h.order_id = o.id AND h.new_status = 'EN_ESPERA' AND h.old_status IS NOT NULL) AS confirmed_at,
                       EXISTS (SELECT 1 FROM order_history h WHERE h.order_id = o.id
                               AND h.new_status = 'CANCELADO' AND h.old_status = 'BORRADOR') AS was_discarded
                       FROM orders o'''):
                created = _local(row['created_at'])
                if not row['was_discarded'] and _includes(created.date().isoformat(), start, end):
                    by_state[row['status']] = by_state.get(row['status'], 0) + 1
                placed = _local(row['confirmed_at']) if row['confirmed_at'] else created
                if row['status'] != 'BORRADOR' and not row['was_discarded'] and _includes(placed.date().isoformat(), start, end):
                    demand_by_hour[placed.hour] = demand_by_hour.get(placed.hour, 0) + 1
                if row['status'] != 'ENVIADO':
                    continue
                completed = _local(row['completed_at']) if row['completed_at'] is not None else created
                day = completed.date().isoformat()
                if not _includes(day, start, end):
                    continue
                fallbacks += row['completed_at'] is None
                sales[row['id']] = (day, row['subtotal'], (completed.weekday(), completed.hour))
                amounts = dict(completed_orders=1, completed_sales=row['total'])
                add(day, **amounts)
                _increment(by_hour.setdefault(completed.hour, {}), **amounts)

            item_totals = {}
            for row in db.execute('''SELECT i.order_id, i.product_id, i.quantity, i.unit_price,
                                      i.unit_cost, i.chicken_quarters FROM order_items i
                                      JOIN orders o ON o.id = i.order_id WHERE o.status = 'ENVIADO' '''):
                order_id = row['order_id']
                if order_id not in sales:
                    continue
                quantity = row['quantity']
                item_sales = quantity * row['unit_price']
                cost = quantity * row['unit_cost']
                quarters = row['chicken_quarters']
                item_totals[order_id] = item_totals.get(order_id, 0) + item_sales
                _increment(by_product.setdefault(row['product_id'], {}), quantity=quantity,
                           item_sales=item_sales, product_cost=cost, chicken_quarters=quarters)
                day, _, slot = sales[order_id]
                sold_by_weekday_hour[slot] = sold_by_weekday_hour.get(slot, 0) + quantity
                add(day, product_cost=cost, chicken_quarters=quarters)

            for row in db.execute("SELECT created_at, amount FROM payments WHERE status = 'RECIBIDO'"):
                day = _local(row['created_at']).date().isoformat()
                if _includes(day, start, end):
                    add(day, payments_received=row['amount'])
            for row in db.execute('''SELECT x.cancelled_at, x.incurred_cost, x.refunded, x.order_value,
                    EXISTS (SELECT 1 FROM order_history h WHERE h.order_id = x.order_id
                            AND h.new_status = 'CANCELADO' AND h.old_status = 'BORRADOR') AS was_discarded
                    FROM cancellations x'''):
                day = _local(row['cancelled_at']).date().isoformat()
                if _includes(day, start, end) and not row['was_discarded']:
                    add(day, cancellation_costs=row['incurred_cost'], refunds=row['refunded'])
                    cancelled_value += row['order_value']
                    cancellation_count += 1
            for row in db.execute('SELECT date, amount FROM expenses'):
                if _includes(row['date'], start, end):
                    add(row['date'], operating_expenses=row['amount'])

        return dict(totals=totals, by_date=dict(sorted(by_date.items())), by_hour=dict(sorted(by_hour.items())),
                    demand_by_hour=dict(sorted(demand_by_hour.items())), cancelled_value=cancelled_value,
                    cancellation_count=cancellation_count,
                    by_product=dict(sorted(by_product.items())), by_state=dict(sorted(by_state.items())),
                    sold_by_weekday_hour=dict(sorted(sold_by_weekday_hour.items())),
                    completeness=dict(completion_date_fallbacks=fallbacks,
                                      incomplete_order_items=sum(item_totals.get(order_id) != subtotal
                                                                 for order_id, (_, subtotal, _) in sales.items()),
                                      guidance=_GUIDANCE))

    def collections(self, start_date=None, end_date=None):
        """Money still to collect: confirmed, non-cancelled orders minus RECIBIDO payments.

        Grouped by chosen method and by confirmation date in Bogotá (creation date if the event is
        missing). It does not change any sales or profit figure.
        """
        start, end = _period(start_date, end_date)
        result = dict(due=0, orders=0, sent_due=0, sent_orders=0, with_receipt=0, by_method={}, by_day={})
        with transaction(self.path, write=False) as db:
            for row in db.execute('''SELECT o.status, o.total, o.payment_method, o.created_at,
                       (SELECT min(h.changed_at) FROM order_history h WHERE h.order_id = o.id
                        AND h.new_status = 'EN_ESPERA' AND h.old_status IS NOT NULL) AS confirmed_at,
                       (SELECT coalesce(sum(p.amount), 0) FROM payments p
                        WHERE p.order_id = o.id AND p.status = 'RECIBIDO') AS received,
                       EXISTS (SELECT 1 FROM payment_receipts r WHERE r.order_id = o.id) AS has_receipt
                       FROM orders o WHERE o.status NOT IN ('BORRADOR', 'CANCELADO')
                         AND o.payment_status IN ('PENDIENTE', 'PARCIAL')'''):
                day = _local(row['confirmed_at'] or row['created_at']).date().isoformat()
                due = row['total'] - row['received']
                if due <= 0 or not _includes(day, start, end):
                    continue
                method = row['payment_method'] or 'sin método'
                _increment(result, due=due, orders=1, with_receipt=row['has_receipt'])
                if row['status'] == 'ENVIADO':
                    _increment(result, sent_due=due, sent_orders=1)
                _increment(result['by_method'].setdefault(method, {}), orders=1, due=due)
                _increment(result['by_day'].setdefault((day, method), {}), orders=1, due=due)
        result['by_method'] = dict(sorted(result['by_method'].items()))
        result['by_day'] = dict(sorted(result['by_day'].items()))
        return result

    def collections_csv(self, start_date=None, end_date=None):
        """Outstanding amounts by confirmation date and method; no order IDs, names or contact data."""
        rows = [(day, method, values['orders'], values['due'])
                for (day, method), values in self.collections(start_date, end_date)['by_day'].items()]
        return _csv(('fecha_confirmacion', 'metodo', 'pedidos', 'por_cobrar'), rows)

    def aggregate_csv(self, start_date=None, end_date=None):
        """Export aggregate metrics with product IDs, never mutable catalog text."""
        report = self.report(start_date, end_date)
        rows = [('totals', '', metric, value) for metric, value in report['totals'].items()]
        for section in ('by_date', 'by_hour', 'by_product'):
            for group, metrics in report[section].items():
                rows.extend((section, group, metric, value) for metric, value in metrics.items())
        rows.extend(('by_state', group, 'orders', count) for group, count in report['by_state'].items())
        return _csv(('section', 'group', 'metric', 'value'), rows)

    @staticmethod
    def statistics_csv(view, rows):
        """Serialize selected aggregate rows (fixed labels, dates, and numeric product IDs)."""
        header = ('origen', 'zona_horaria', 'vista', 'periodo', 'desde', 'hasta',
                  'serie', 'grupo', 'indicador', 'unidad', 'valor')
        return _csv(header, (('SQLite (datos reales)', 'America/Bogota', view, *row) for row in rows))

    def orders_csv(self, start_date=None, end_date=None, *, statuses=None):
        """Export order amounts and current status by creation date, without identifiers or free text."""
        start, end = _period(start_date, end_date)
        allowed = None if statuses is None else frozenset(statuses)
        with transaction(self.path, write=False) as db:
            rows = []
            for row in db.execute('''SELECT created_at, status, subtotal, delivery_fee, discount, total
                                     FROM orders ORDER BY created_at, id'''):
                day = _local(row['created_at']).date().isoformat()
                if _includes(day, start, end) and (allowed is None or row['status'] in allowed):
                    rows.append((day, *(row[key] for key in _ORDER_HEADER[1:])))
        return _csv(_ORDER_HEADER, rows)
