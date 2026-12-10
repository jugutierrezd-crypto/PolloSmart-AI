"""Read models for operations; writes belong to the restaurant service."""
from datetime import UTC, datetime, time, timedelta
from unicodedata import combining, normalize
from zoneinfo import ZoneInfo

from app.database.sqlite import transaction

BOGOTA = ZoneInfo('America/Bogota')
ACTIVE_STATES = ('EN_ESPERA', 'EN_PROCESO')
# Legacy requests on already-sent orders must still reach the admin.
ATTENTION_STATES = (*ACTIVE_STATES, 'ENVIADO')
CONFIRMED_AT = '''(SELECT min(h.changed_at) FROM order_history h WHERE h.order_id = o.id
                   AND h.new_status = 'EN_ESPERA' AND h.old_status IS NOT NULL)'''
PENDING = "r.status = 'PENDIENTE' AND r.rejected_at IS NULL"
UNPAID = "o.status NOT IN ('BORRADOR', 'CANCELADO') AND o.payment_status IN ('PENDIENTE', 'PARCIAL')"
DISPLAY_NAME = 'coalesce(o.customer_name, c.name)'
DISPLAY_PHONE = 'coalesce(o.customer_phone, c.phone)'


def _fold(value):
    return ''.join(char for char in normalize('NFD', value.casefold()) if not combining(char))


def active_order_count(path):
    with transaction(path, write=False) as db:
        return db.execute('SELECT count(*) FROM orders WHERE status IN (?, ?)', ACTIVE_STATES).fetchone()[0]


HOME_ATTENTION_LIMIT = 5
ATTENTION_MATCHES = f'''FROM orders o LEFT JOIN cancellation_requests r ON r.order_id = o.id
                WHERE o.status IN (?, ?, ?) AND (({PENDING}) OR
                    (o.status = 'EN_ESPERA' AND {CONFIRMED_AT} <= ?))'''


def attention_orders(path, now, wait_minutes, *, size=HOME_ATTENTION_LIMIT, offset=0):
    """Return the requested page and exact queue size from one read snapshot."""
    cutoff = (now.astimezone(UTC) - timedelta(minutes=wait_minutes)).strftime('%Y-%m-%d %H:%M:%S')
    params = (*ATTENTION_STATES, cutoff)
    with transaction(path, write=False) as db:
        total = db.execute(f'SELECT count(*) {ATTENTION_MATCHES}', params).fetchone()[0]
        rows = [dict(row) for row in db.execute(f'''SELECT o.id, coalesce(({PENDING}), 0) AS pending
                {ATTENTION_MATCHES}
                ORDER BY pending DESC, coalesce({CONFIRMED_AT}, o.created_at), o.id
                LIMIT ? OFFSET ?''', (*params, size, offset))]
    return rows, total


def new_order_count(path, now, wait_minutes):
    """Orders waiting to be accepted that have not reached the threshold; older ones are in attention_orders."""
    cutoff = (now.astimezone(UTC) - timedelta(minutes=wait_minutes)).strftime('%Y-%m-%d %H:%M:%S')
    with transaction(path, write=False) as db:
        return db.execute(f'''SELECT count(*) FROM orders o WHERE o.status = 'EN_ESPERA'
                              AND ({CONFIRMED_AT} IS NULL OR {CONFIRMED_AT} > ?)''', (cutoff,)).fetchone()[0]


def order_contact(path, order_id):
    with transaction(path, write=False) as db:
        return db.execute(f'''SELECT {DISPLAY_NAME}, {DISPLAY_PHONE}
                           FROM orders o JOIN customers c ON c.id = o.customer_id
                           WHERE o.id = ?''', (order_id,)).fetchone()


def order_page(path, start, end, *, statuses, search='', method=None, offset=0, size=40,
               pending_only=False, active_board=False, unpaid_only=False):
    if not statuses or end < start:
        return [], False
    lower = datetime.combine(start, time.min, BOGOTA).astimezone(UTC)
    upper = datetime.combine(end + timedelta(days=1), time.min, BOGOTA).astimezone(UTC)
    joined = '''FROM orders o JOIN customers c ON c.id = o.customer_id
                LEFT JOIN cancellation_requests r ON r.order_id = o.id
                LEFT JOIN cancellations x ON x.order_id = o.id'''
    clauses = ['o.created_at >= ?', 'o.created_at < ?',
               'o.status IN (' + ','.join('?' for _ in statuses) + ')']
    params = [lower.strftime('%Y-%m-%d %H:%M:%S'), upper.strftime('%Y-%m-%d %H:%M:%S'), *statuses]
    search = search.strip().lstrip('#').strip()
    fold = _fold  # Accent-insensitive in every listing, not only the active board.
    if search:
        if search.isascii() and search.isdecimal():
            clauses.append('CAST(o.id AS TEXT) = ?')
            params.append(search.lstrip('0') or '0')
        else:
            clauses.append(f'instr(casefold({DISPLAY_NAME}), ?) > 0')
            params.append(fold(search))
    if method:
        clauses.append('o.payment_method = ?')
        params.append(method)
    if unpaid_only:  # Money still to collect: confirmed, not cancelled, not fully paid.
        clauses.append(UNPAID)
    if pending_only:
        clauses.append(PENDING)
    ordering = 'coalesce(confirmed_at, o.created_at), o.id' if active_board else 'o.created_at DESC, o.id DESC'
    with transaction(path, write=False) as db:
        db.create_function('casefold', 1, fold, deterministic=True)
        rows = [dict(row) for row in db.execute(f'''SELECT o.*, {DISPLAY_NAME} AS display_name,
                {DISPLAY_PHONE} AS display_phone,
                CASE WHEN r.rejected_at IS NOT NULL THEN 'RECHAZADA' ELSE r.status END AS request_status,
                r.reason AS request_reason,
                x.reason AS cancellation_reason, x.actor AS cancellation_actor,
                x.order_value AS cancelled_value, x.incurred_cost, x.refunded,
                {CONFIRMED_AT} AS confirmed_at,
                (SELECT count(*) FROM payment_receipts pr WHERE pr.order_id = o.id) AS receipts
                ''' + joined + ' WHERE ' + ' AND '.join(clauses) +
                f' ORDER BY {ordering} LIMIT ? OFFSET ?', (*params, size + 1, offset))]
        if len(rows) > size:
            more = True
            rows.pop()
        else:
            more = False
        if rows:
            items = {row['id']: [] for row in rows}
            for item in db.execute('''SELECT i.*, p.name AS product_name FROM order_items i
                    JOIN products p ON p.id = i.product_id WHERE i.order_id IN ('''
                    + ','.join('?' for _ in items) + ') ORDER BY i.id', tuple(items)):
                items[item['order_id']].append(dict(item))
            for row in rows:
                row['items'] = items[row['id']]
    return rows, more


def payment_methods(path):
    with transaction(path, write=False) as db:
        return [row[0] for row in db.execute('''SELECT DISTINCT payment_method FROM orders
                WHERE payment_method IS NOT NULL ORDER BY payment_method''')]


def earliest_order_date(path, fallback):
    with transaction(path, write=False) as db:
        stamp = db.execute('SELECT min(created_at) FROM orders').fetchone()[0]
    return min(datetime.fromisoformat(stamp).replace(tzinfo=UTC).astimezone(BOGOTA).date(), fallback) if stamp else fallback


def order_receipts(path, order_id):
    """Transfer receipts the customer sent for one order (file references only, never images)."""
    with transaction(path, write=False) as db:
        return [dict(row) for row in db.execute('''SELECT kind, received_at, forwarded_at FROM payment_receipts
                                                   WHERE order_id = ? ORDER BY id''', (order_id,))]
