"""Statistics data for the admin assistant: hand-computed figures, rejected periods and tool choice.

Temporary SQLite and a simulated model only: no Ollama, no network.
"""
import json
from datetime import date
from pathlib import Path

import pytest

from app.agents.admin import presentation
from app.agents.admin.mining_assistant import TOOL_GUIDE, AdminMiningAssistant
from app.agents.admin.periods import PeriodError, resolve
from app.agents.admin.router import route
from app.agents.admin.statistics import AdminData
from app.database.sqlite import initialize, transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.services.restaurant import Restaurant

TODAY = date(2026, 5, 20)  # Wednesday: «this week» is 18 to 20 May.
WEEK = ('2026-05-18', '2026-05-20')
PERIODIC = ('resumen_negocio', 'cobranza', 'productos', 'ventas_por_dia', 'comparar_periodos')


@pytest.fixture(scope='module')
def shop(tmp_path_factory):
    path = tmp_path_factory.mktemp('admin_statistics') / 'shop.sqlite3'
    initialize(path)
    restaurant, catalog = Restaurant(path), Catalog(path)
    customer = restaurant.register_customer('Persona Secreta', 987, '3115550000', 'Calle Secreta 1')

    def product(name, category, price, cost, quarters=0):
        return catalog.create_product(sku=name, name=name, description='', category=category, price=price,
                                      cost=cost, chicken_quarters=quarters)

    whole = product('Pollo entero', 'Pollos', 40000, 20000, 4)
    soda = product('Gaseosa familiar', 'Bebidas', 5000, 4000)
    premium = product('Caja premium', 'Especiales', 100000, 10000, 1)
    fillers = [product(f'Salsa {letter}', 'Salsas', 1000, 900) for letter in 'ABCDEF']

    def order(key, items, day, *, shipped=False, paid=(), method=None):
        number = restaurant.create_order(customer, 'Calle Secreta 1', key)
        for product_id, quantity in items:
            restaurant.add_product(number, product_id, quantity)
        restaurant.confirm_order(number)
        if shipped:
            for status in ('EN_PROCESO', 'ENVIADO'):
                restaurant.update_status(number, status, actor='administrador')
        for amount, payment_method in paid:
            restaurant.register_payment(number, payment_method, amount)
        with transaction(path) as db:
            db.execute('UPDATE orders SET created_at = ? WHERE id = ?', (f'{day} 15:00:00', number))
            db.execute('UPDATE order_history SET changed_at = ? WHERE order_id = ?', (f'{day} 17:00:00', number))
            db.execute('UPDATE payments SET created_at = ? WHERE order_id = ?', (f'{day} 18:00:00', number))
            if method:
                db.execute('UPDATE orders SET payment_method = ? WHERE id = ?', (method, number))
        return number

    order('o1', [(whole, 2), (soda, 1)], '2026-05-18', shipped=True, paid=[(85000, 'efectivo')])
    order('o2', [*((f, 10) for f in fillers), (premium, 1)], '2026-05-19', shipped=True, method='transferencia')
    order('o3', [(whole, 1)], '2026-05-20', paid=[(10000, 'transferencia')])
    cancelled = order('o4', [(whole, 1)], '2026-05-19', paid=[(40000, 'efectivo')])
    restaurant.cancel_order(cancelled, 'Motivo secreto', 'administrador', incurred_cost=3000, refunded=40000)
    with transaction(path) as db:
        db.execute("UPDATE cancellations SET cancelled_at = '2026-05-19 19:00:00'")
    order('o5', [(whole, 1)], '2026-05-12', shipped=True, paid=[(40000, 'efectivo')])
    analytics = Analytics(path)
    analytics.register_expense('2026-05-18', 'Servicios', 'Gasto sintético', 5000)
    analytics.register_expense('2026-05-01', 'Arriendo', 'Gasto sintético', 7000)
    return path


@pytest.fixture(scope='module')
def data(shop):
    return AdminData(shop, today=TODAY)


def forbidden(*_):
    raise AssertionError('the model was called')


def direct(path):
    return AdminMiningAssistant(path, executor_factory=forbidden, today=TODAY)


def dump(path):
    with transaction(path, write=False) as db:
        return tuple(db.iterdump())


def test_business_summary_matches_hand_computed_figures(data):
    found = data.resumen_negocio('esta_semana')
    assert found['period'] == {'start': WEEK[0], 'end': WEEK[1]}
    expected = {'completed_orders': 2, 'completed_sales_cop': 245000, 'product_cost_cop': 108000,
                'gross_profit_cop': 137000, 'operating_expenses_cop': 5000, 'cancellation_costs_cop': 3000,
                'net_profit_cop': 129000, 'net_margin_pct': 52.7, 'average_ticket_cop': 122500,
                'payments_received_cop': 135000, 'refunds_cop': 40000, 'equivalent_chickens': 2.25,
                'collections_due_cop': 190000, 'collections_pending_orders': 2, 'cancellation_count': 1,
                'cancellation_rate_pct': 25.0, 'cancelled_value_cop': 40000}
    assert {key: found[key] for key in expected} == expected


def test_collections_match_the_service(data, shop):
    found, service = data.cobranza('esta_semana'), Analytics(shop).collections(*WEEK)
    assert (found['due_cop'], found['pending_orders']) == (190000, 2) == (service['due'], service['orders'])
    assert (found['sent_due_cop'], found['sent_orders'], found['with_receipt']) == (160000, 1, 0)
    assert found['by_method'] == [{'method': 'transferencia', 'orders': 2, 'due_cop': 190000}]
    assert [(r['date'], r['due_cop']) for r in found['by_day']] == [('2026-05-19', 160000), ('2026-05-20', 30000)]
    assert found['due_all_dates_cop'] == Analytics(shop).collections()['due'] == 190000


def test_products_categories_chickens_and_demand(data):
    found = data.productos('esta_semana')
    assert found['units_sold'] == 64 and found['equivalent_chickens'] == 2.25
    assert [p['units'] for p in found['products']] == [10] * 6 + [2, 1, 1]
    assert found['most_profitable'][0]['name'] == 'Caja premium'
    assert found['most_profitable'][0]['gross_margin_cop'] == 90000
    assert [(c['category'], c['units'], c['sales_cop'], c['gross_margin_cop']) for c in found['categories']] == [
        ('Especiales', 1, 100000, 90000), ('Pollos', 2, 80000, 40000), ('Salsas', 60, 60000, 6000),
        ('Bebidas', 1, 5000, 1000)]
    assert found['units_by_weekday'] == [{'day': 'lunes', 'units': 3}, {'day': 'martes', 'units': 61}]
    assert found['units_by_hour'] == [{'hour': '12:00', 'units': 64}]


def test_daily_sales_and_payments(data):
    found = data.ventas_por_dia('esta_semana')
    assert [(d['date'], d['completed_sales_cop'], d['payments_received_cop']) for d in found['days']] == [
        ('2026-05-18', 85000, 85000), ('2026-05-19', 160000, 40000), ('2026-05-20', 0, 10000)]
    assert (found['completed_sales_cop'], found['payments_received_cop'], found['days_omitted']) == (245000, 135000, 0)


def test_comparison_uses_the_previous_period_of_equal_length(data):
    found = data.comparar_periodos(fecha_inicio='2026-05-14', fecha_fin='2026-05-20')
    assert (found['previous']['start'], found['previous']['end']) == ('2026-05-07', '2026-05-13')
    assert found['selected']['completed_sales_cop'] == 245000
    assert found['previous']['completed_sales_cop'] == 40000
    assert data.comparar_periodos()['period'] == {'start': '2026-05-14', 'end': '2026-05-20'}
    assert data.comparar_periodos('todo')['status'] == 'invalid_period'


def test_every_result_says_period_units_source_and_limits(data):
    for name in PERIODIC:
        found = getattr(data, name)('este_mes')
        assert found['period'] == {'start': '2026-05-01', 'end': '2026-05-20'}, name
        assert found['units'] and found['source'] and found['limitations'], name


def test_ml_tools_also_describe_their_data(shop):
    trace = []
    tools = {t.name: t for t in direct(shop)._build_tools(trace)}
    for name in ('patrones_de_compra', 'resumen_mensual'):
        found = json.loads(tools[name].invoke({}))
        assert found['units'] and found['source'] and found['limitations'] and 'period' in found


def test_results_carry_no_customer_data_and_nothing_is_written(data, shop):
    before = dump(shop)
    serialized = json.dumps([getattr(data, name)('este_mes') for name in PERIODIC], ensure_ascii=False)
    assert not any(secret in serialized for secret in ('Persona Secreta', '3115550000', 'Calle Secreta', 'Motivo'))
    assert dump(shop) == before


@pytest.mark.parametrize('arguments', [
    {'periodo': 'trimestre'}, {'fecha_inicio': '2026-13-45'}, {'fecha_fin': '2026-02-30'}, {'fecha_inicio': 'ayer'},
    {'fecha_inicio': '2026-05-20', 'fecha_fin': '2026-05-01'}, {'periodo': 'hoy', 'fecha_inicio': '2026-05-01'},
    {'fecha_inicio': "2026-05-01' OR 1=1"}])
def test_invalid_periods_are_rejected_by_every_tool(data, arguments):
    for name in PERIODIC:
        found = getattr(data, name)(**arguments)
        assert found['status'] == 'invalid_period' and found['reason'], name
        assert not any(key.endswith('_cop') for key in found), name


@pytest.mark.parametrize('keyword, expected', [
    ('', (None, None)), ('todo', (None, None)), ('hoy', ('2026-05-20', '2026-05-20')),
    ('ayer', ('2026-05-19', '2026-05-19')), ('ultimos_7_dias', ('2026-05-14', '2026-05-20')),
    ('esta_semana', WEEK), ('semana_pasada', ('2026-05-11', '2026-05-17')),
    ('este_mes', ('2026-05-01', '2026-05-20')), ('mes_pasado', ('2026-04-01', '2026-04-30')),
    ('este_anio', ('2026-01-01', '2026-05-20'))])
def test_period_keywords(keyword, expected):
    assert resolve(keyword, today=TODAY) == expected


def test_unknown_keyword_raises():
    with pytest.raises(PeriodError):
        resolve('siempre', today=TODAY)


@pytest.mark.parametrize('question, tool, period, answer', [
    ('¿Cuánto vendimos esta semana?', 'resumen_negocio', 'esta_semana', '$245.000'),
    ('¿Cuáles fueron las ventas de la semana pasada?', 'resumen_negocio', 'semana_pasada', '$40.000'),
    ('¿Cuál fue la utilidad esta semana?', 'resumen_negocio', 'esta_semana', '$129.000'),
    ('¿Qué margen tuvimos este mes?', 'resumen_negocio', 'este_mes', 'margen'),
    ('¿Cuál es la utilidad bruta de esta semana?', 'resumen_negocio', 'esta_semana', '$137.000'),
    ('¿Cuáles fueron los gastos de este mes?', 'resumen_negocio', 'este_mes', '$12.000'),
    ('¿Qué categoría vende más esta semana?', 'productos', 'esta_semana', 'Especiales'),
    ('¿Cuántos pollos vendimos esta semana?', 'productos', 'esta_semana', '2,2 pollos'),
    ('¿Cuáles son los productos más rentables?', 'productos', None, 'Caja premium'),
    ('¿Qué producto se vende más esta semana?', 'productos', 'esta_semana', '10 unidades'),
    ('¿Cuánto falta cobrar por método de pago?', 'cobranza', None, 'transferencia'),
    ('¿Cuánto falta cobrar por día?', 'cobranza', None, '19 may 2026'),
    ('¿Cuántos pedidos enviados están sin cobrar?', 'cobranza', None, '$160.000'),
    ('¿Cuántas cancelaciones hubo esta semana?', 'resumen_negocio', 'esta_semana', '1 cancelación'),
    ('¿Cuál es la tasa de cancelación de esta semana?', 'resumen_negocio', 'esta_semana', '25 %'),
    ('¿Cuánto reembolsamos esta semana?', 'resumen_negocio', 'esta_semana', '$40.000'),
    ('¿Cuántos pagos recibidos hubo esta semana?', 'resumen_negocio', 'esta_semana', '$135.000'),
    ('¿Cuál fue el ticket promedio esta semana?', 'resumen_negocio', 'esta_semana', '$122.500'),
    ('Ventas por día de esta semana', 'ventas_por_dia', 'esta_semana', '19 may 2026'),
    ('Compará las ventas de este mes con el mes pasado', 'comparar_periodos', 'este_mes', '$285.000'),
    ('¿Qué día de la semana vendemos más?', 'productos', None, 'martes'),
    ('¿Cuántos pedidos hay en espera?', 'resumen_negocio', None, '1 pedido')])
def test_the_right_tool_answers_each_typical_question(shop, question, tool, period, answer):
    result = direct(shop).ask(question)
    used = [item['tool'] for item in result['trace']]
    assert used == [tool] and result['in_scope']
    assert result['trace'][0]['args'].get('periodo') == period
    assert answer in result['answer'], result['answer']
    assert all(part in result['footer'] for part in ('Periodo:', 'Unidad:', 'Fuente:', 'Ojo:'))
    assert len(result['answer']) <= 220


def test_an_impossible_date_is_answered_with_the_rejection(shop):
    result = direct(shop).ask('¿Cuánto vendimos el 2026-02-30?')
    assert 'La fecha no es válida' in result['answer'] and result['chart'] is None


@pytest.mark.parametrize('question', [
    '¿Cómo va el negocio?', '¿Cuánto vendimos hace dos semanas?', '¿Cuánto vendimos el 5 de mayo?',
    '¿Cuánto vendimos en el trimestre?', '¿Cuántos gastos en arriendo hubo?', '¿Cuántos gastos por categoría?',
    '¿Cuántos pedidos pendientes hay?', '¿Cómo puedo vender más?', '¿Cuánto cobramos de domicilios?',
    'Ventas de la semana pasada y de ayer', '¿Cuánto vendimos en la noche?'])
def test_unclear_questions_are_left_to_the_model(question):
    assert route(question, TODAY, ['Pollo entero']) is None


@pytest.mark.parametrize('question, args', [
    ('Ventas en abril', {'fecha_inicio': '2026-04-01', 'fecha_fin': '2026-04-30'}),
    ('Ventas en diciembre', {'fecha_inicio': '2025-12-01', 'fecha_fin': '2025-12-31'}),
    ('Ventas desde 2026-05-01 hasta 2026-05-15', {'fecha_inicio': '2026-05-01', 'fecha_fin': '2026-05-15'}),
    ('Ventas desde 2026-05-01', {'fecha_inicio': '2026-05-01'}),
    ('Ventas de ayer', {'periodo': 'ayer'}), ('Ventas de los últimos 7 días', {'periodo': 'ultimos_7_dias'}),
    ('Ventas en total', {})])
def test_periods_are_read_from_the_question(question, args):
    assert route(question, TODAY) == ('resumen_negocio', args)


def test_the_model_gets_the_date_and_the_tool_guide(shop):
    seen = {}

    class Model:
        def __init__(self, prompt):
            seen['system'] = prompt.format_messages(input='x', agent_scratchpad=[])[0].content

        def invoke(self, _payload):
            return {'output': 'Podés preguntarme por las ventas del negocio.'}

    AdminMiningAssistant(shop, executor_factory=lambda _t, prompt: Model(prompt), today=TODAY).ask('¿Cómo va el negocio?')
    assert TOOL_GUIDE in seen['system'] and 'Hoy es miércoles 2026-05-20' in seen['system']
    for tool in ('resumen_negocio', 'cobranza', 'productos', 'ventas_por_dia', 'comparar_periodos'):
        assert tool in TOOL_GUIDE


@pytest.mark.parametrize('tool', PERIODIC)
def test_the_model_can_choose_each_new_tool(shop, tool):
    class Model:
        def __init__(self, tools):
            self.tools = {t.name: t for t in tools}

        def invoke(self, _payload):
            self.tools[tool].invoke({'periodo': 'esta_semana'})
            return {'output': 'Vendiste $999.999.999.'}

    agent = AdminMiningAssistant(shop, executor_factory=lambda tools, _p: Model(tools), today=TODAY)
    result = agent.ask('¿Cómo va el negocio?')
    assert result['trace'][0]['tool'] == tool and result['trace'][0]['args'] == {'periodo': 'esta_semana'}
    assert '999' not in result['answer'] and result['footer']


def test_incomplete_lines_hide_profit_like_the_panel(tmp_path):
    path = tmp_path / 'incomplete.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    customer = restaurant.register_customer('Sintético', 1, '3000000000', 'Calle 1')
    item = Catalog(path).create_product(sku='x', name='Pollo entero', description='', category='Pollos',
                                        price=1000, cost=500, chicken_quarters=4)
    number = restaurant.create_order(customer, 'Calle 1', 'k')
    restaurant.add_product(number, item, 1)
    restaurant.confirm_order(number)
    for status in ('EN_PROCESO', 'ENVIADO'):
        restaurant.update_status(number, status, actor='administrador')
    with transaction(path) as db:
        db.execute('DELETE FROM order_items')
    found = AdminData(path, today=TODAY).resumen_negocio()
    assert found['gross_profit_cop'] is None and found['net_profit_cop'] is None
    assert found['equivalent_chickens'] is None and found['incomplete_order_items'] == 1
    for question in ('¿Cuál fue la utilidad?', '¿Cuál es la utilidad bruta?', '¿En qué costos se va la plata?',
                     '¿Cuántos pollos salieron?'):
        answer = presentation.compose(question, [{'tool': 'resumen_negocio', 'data': found}])['answer']
        assert 'líneas incompletas' in answer, question


def test_customer_bot_has_no_access_to_admin_tools():
    root = Path(__file__).resolve().parents[1] / 'app'
    for folder in ('telegram_bot', 'tools', 'agents/customer'):
        for source in (root / folder).glob('*.py'):
            assert 'agents.admin' not in source.read_text(encoding='utf-8'), source
