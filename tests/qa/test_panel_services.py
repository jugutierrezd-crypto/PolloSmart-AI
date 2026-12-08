"""QA del panel: pedidos, productos, estadísticas, CSV y rendimiento (26 pruebas)."""
import csv
from datetime import datetime, timedelta
from io import StringIO
from time import perf_counter

import pytest

from app.database.sqlite import transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from dashboard.order_queries import BOGOTA, attention_orders, order_page
from dashboard.views.reports import profit

pytestmark = pytest.mark.qa
ADMIN = 'administrador'
ACTIVE = ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO')


def today():
    return datetime.now(BOGOTA).date()


def page(env, **options):
    options.setdefault('statuses', ACTIVE)
    return order_page(env.path, today(), today(), **options)


def complete(env, order_id):
    for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
        env.restaurant.update_status(order_id, status, actor=ADMIN)


# --- Pedidos: filtros, paginación, estados y cancelaciones (10) ---

def test_status_filter(env):
    chat = env.chat()
    waiting, preparing = chat.order(), chat.order('1 cuarto de pollo')
    env.restaurant.update_status(preparing, 'EN_PROCESO', actor=ADMIN)
    rows, _ = page(env, statuses=('EN_PROCESO',))
    assert [row['id'] for row in rows] == [preparing] and waiting != preparing


def test_search_by_order_number(env):
    chat = env.chat()
    first, second = chat.order(), chat.order('1 cuarto de pollo')
    rows, _ = page(env, search=f'#{second}')
    assert [row['id'] for row in rows] == [second] and first != second


def test_active_board_search_ignores_accents(env):
    env.chat().order(name='José Ñúñez')
    rows, _ = page(env, search='jose nunez', active_board=True)
    assert [row['display_name'] for row in rows] == ['José Ñúñez']


def test_history_search_ignores_accents(env):
    order_id = env.chat().order(name='José Ñúñez')
    complete(env, order_id)
    rows, _ = page(env, statuses=('COMPLETADO', 'CANCELADO'), search='jose')
    assert [row['id'] for row in rows] == [order_id]


def test_pagination_reports_more_pages(env):
    chat = env.chat()
    for _ in range(3):
        chat.order('1 cuarto de pollo')
    first, more = page(env, size=2)
    second, more_after = page(env, size=2, offset=2)
    assert len(first) == 2 and more and len(second) == 1 and not more_after


def test_reversed_dates_return_nothing(env):
    env.chat().order()
    assert order_page(env.path, today(), today() - timedelta(days=1), statuses=ACTIVE) == ([], False)


def test_payment_method_filter(env):
    chat = env.chat()
    cash, transfer = chat.order(), chat.order('1 cuarto de pollo', payment='transferencia')
    rows, _ = page(env, method='transferencia')
    assert [row['id'] for row in rows] == [transfer] and cash != transfer


def test_status_cannot_skip_steps(env):
    order_id = env.chat().order()
    with pytest.raises(ValueError):
        env.restaurant.update_status(order_id, 'ENVIADO', actor=ADMIN)
    with pytest.raises(ValueError):
        env.restaurant.update_status(order_id, 'EN_PROCESO', actor='cliente')
    assert env.restaurant.get_order(order_id)['status'] == 'EN_ESPERA'


def test_admin_cannot_cancel_sent_order(env):
    order_id = env.chat().order()
    env.restaurant.update_status(order_id, 'EN_PROCESO', actor=ADMIN)
    env.restaurant.update_status(order_id, 'ENVIADO', actor=ADMIN)
    with pytest.raises(ValueError):
        env.restaurant.cancel_order(order_id, 'Motivo', ADMIN)
    with pytest.raises(ValueError):
        env.restaurant.cancel_order(order_id, 'Motivo', ADMIN, refunded=1000)


def test_attention_puts_requests_first(env):
    chat = env.chat()
    waiting, requested = chat.order(), chat.order('1 cuarto de pollo')
    env.restaurant.update_status(requested, 'EN_PROCESO', actor=ADMIN)
    chat.say(f'/cancelar {requested} Tarda mucho')
    rows, total = attention_orders(env.path, datetime.now(BOGOTA) + timedelta(hours=1), 10)
    assert total == 2 and [row['id'] for row in rows] == [requested, waiting]


# --- Productos (6) ---

def new_product(catalog, **changes):
    fields = dict(sku='qa-1', name='Ensalada', description='Porción', category='Acompañamientos',
                  price=6000, cost=2000, chicken_quarters=0)
    return catalog.create_product(**{**fields, **changes})


def test_create_and_read_product(env):
    catalog = Catalog(env.path)
    product = catalog.get_product(new_product(catalog))
    assert (product['name'], product['price'], product['available']) == ('Ensalada', 6000, 1)


def test_duplicate_sku_is_rejected(env):
    catalog = Catalog(env.path)
    new_product(catalog)
    with pytest.raises(ValueError, match='SKU'):
        new_product(catalog, name='Otra')


@pytest.mark.parametrize('changes', [{'name': '  '}, {'price': -1}])
def test_invalid_product_data_is_rejected(env, changes):
    with pytest.raises(ValueError):
        new_product(Catalog(env.path), **changes)


def test_updating_unknown_product_is_rejected(env):
    with pytest.raises(ValueError, match='not found'):
        Catalog(env.path).update_product(999, price=1000)


def test_category_spelling_does_not_split_bot_menu(env):
    new_product(Catalog(env.path), category='pollos ')
    labels = [label for label, _ in env.chat().say('/menu').buttons]
    assert labels.count('Pollos') + labels.count('pollos') == 1


# --- Estadísticas, fórmulas y CSV (8) ---

def test_sales_count_only_completed_orders(env):
    chat = env.chat()
    complete(env, chat.order())                       # 83.000
    chat.order('1 cuarto de pollo')                   # En espera: no es venta
    cancelled = chat.order('1 medio pollo')
    chat.say(f'/cancelar {cancelled} Motivo')
    chat.say('1 pollo entero')                        # Borrador
    totals = Analytics(env.path).report(today(), today())['totals']
    assert (totals['completed_orders'], totals['completed_sales']) == (1, 83000)


def test_profit_formulas(env):
    complete(env, env.chat().order())                 # Ventas 83.000; costo 2 × 23.000
    analytics = Analytics(env.path)
    analytics.register_expense(today(), 'Gas', 'Pipeta', 10000)
    report = analytics.report(today(), today())
    assert profit(report) == (83000 - 46000, 83000 - 46000 - 10000)


def test_cancellation_costs_reduce_net_profit(env):
    chat = env.chat()
    complete(env, chat.order())
    cancelled = chat.order('1 cuarto de pollo')
    env.restaurant.cancel_order(cancelled, 'Sin domiciliario', ADMIN, incurred_cost=3000)
    gross, net = profit(Analytics(env.path).report(today(), today()))
    assert gross - net == 3000


def test_profit_is_unknown_without_data(env):
    assert profit(Analytics(env.path).report(today(), today())) == (None, None)


def test_inconsistent_lines_hide_profit(env):
    order_id = env.chat().order()
    complete(env, order_id)
    with transaction(env.path) as db:
        db.execute('UPDATE order_items SET quantity = 1 WHERE order_id = ?', (order_id,))
    assert profit(Analytics(env.path).report(today(), today())) == (None, None)


def test_discarded_drafts_are_not_cancellations(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.tap(chat.button(chat.say('/cancelar'), 'discard:'))
    assert Analytics(env.path).report(today(), today())['cancellation_count'] == 0


def test_orders_csv_has_no_personal_data(env):
    env.chat().order(name='Persona Ficticia', address='Calle Ficticia 123')
    exported = Analytics(env.path).orders_csv(today(), today(), statuses=('EN_ESPERA',))
    rows = list(csv.reader(StringIO(exported)))
    assert rows[0] == ['created_date', 'status', 'subtotal', 'delivery_fee', 'discount', 'total']
    assert len(rows) == 2 and 'Ficticia' not in exported and '3011234567' not in exported


def test_aggregate_csv_uses_ids_not_names(env):
    complete(env, env.chat().order(name='Persona Ficticia'))
    exported = Analytics(env.path).aggregate_csv(today(), today())
    assert 'Pollo entero' not in exported and 'Ficticia' not in exported and 'by_product,1,' in exported


# --- Rendimiento con muchos pedidos (2) ---

@pytest.fixture
def many_orders(env):
    customer = env.restaurant.register_customer('Cliente QA', 999, '3000000000', 'Calle QA 1')
    for number in range(400):
        order_id = env.restaurant.create_order(customer, 'Calle QA 1', f'qa-{number}')
        env.restaurant.add_product(order_id, 1, 1)
        env.restaurant.confirm_order(order_id)
    return env


def test_order_page_is_bounded_and_fast(many_orders):
    started = perf_counter()
    rows, more = page(many_orders, size=40)
    assert len(rows) == 40 and more and perf_counter() - started < 1


def test_attention_queue_is_bounded_and_fast(many_orders):
    started = perf_counter()
    rows, total = attention_orders(many_orders.path, datetime.now(BOGOTA) + timedelta(hours=1), 10)
    assert len(rows) == 5 and total == 400 and perf_counter() - started < 1
