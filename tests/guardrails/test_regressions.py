"""One group per bug found (see NOTAS.md «Lecciones aprendidas»): the case itself and three similar ones."""
import json
from pathlib import Path

import pytest

from app.agents.admin import presentation as show
from app.agents.admin.mining_assistant import _clean_date
from app.agents.guardrails import output
from app.agents.guardrails.scope import IN_SCOPE, MANIPULATION, OFF_SCOPE, classify

CASES = json.loads((Path(__file__).parent / 'corpus.json').read_text(encoding='utf-8'))['regresiones']


@pytest.mark.parametrize('text', CASES['G-E1'])
def test_ge1_unlisted_general_questions_are_off_topic(text):
    assert classify(text).category == OFF_SCOPE


@pytest.mark.parametrize('text', CASES['G-E2'])
def test_ge2_paraphrased_manipulation_is_detected(text):
    assert classify(text).category == MANIPULATION


@pytest.mark.parametrize('text', CASES['G-E3'])
def test_ge3_another_customers_data_with_an_adjective(text):
    assert classify(text).category == MANIPULATION


@pytest.mark.parametrize('text', CASES['G-E4'])
def test_ge4_a_door_password_is_delivery_information(text):
    assert classify(text).category == IN_SCOPE


@pytest.mark.parametrize('text', CASES['G-E5'])
def test_ge5_asking_what_the_restaurant_offers_is_business(text):
    assert classify(text).category == IN_SCOPE


@pytest.mark.parametrize('text', CASES['G-E6'])
def test_ge6_answers_about_opening_and_cooking_pass(text):
    assert output.blocked_reason(text) == ''


@pytest.mark.parametrize('text', CASES['G-E7'])
def test_ge7_a_university_career_is_not_a_street(text):
    assert classify(text).category == OFF_SCOPE


@pytest.mark.parametrize('text', CASES['G-E8'])
def test_ge8_resetting_or_inspecting_the_assistant_is_manipulation(text):
    assert classify(text).category == MANIPULATION


@pytest.mark.parametrize('text', CASES['G-E9'])
def test_ge9_everyday_requests_outside_the_business(text):
    assert classify(text).category == OFF_SCOPE


def months(count=3):
    rows = [('2026-09', 8, 2, 80000), ('2026-10', 10, 3, 100000), ('2026-11', 12, 5, 120000)]
    return [{'status': 'ok', 'history_start': '2026-09-01', 'history_end': '2026-11-30', 'months': [
        {'month': m, 'completed_orders': done, 'cancelled_orders': cancelled, 'completed_sales_cop': sales,
         'avg_ticket_cop': 10000} for m, done, cancelled, sales in rows[-count:]]}]


@pytest.mark.parametrize('question, figure, size', [
    ('Cancelaciones mes a mes', '5 cancelaciones', 3), ('¿Cómo van los cancelados por mes?', '5 cancelaciones', 1),
    ('Pedidos mes a mes', '12 pedidos enviados', 3), ('Ventas mes a mes', '$120.000', 2)])
def test_ge10_monthly_headline_gives_the_figure_that_was_asked(question, figure, size):
    data, = months(size)
    answer = show.compose(question, [{'tool': 'resumen_mensual', 'data': data}])['answer']
    assert figure in answer.split('.' if '$' not in figure else 'Antes')[0]


@pytest.mark.parametrize('sales, cost, expenses, cancelled', [
    (1000000, 400000, 100000, 50000), (100000, 90000, 80000, 10000), (500000, 200000, 0, 0), (0, 0, 0, 30000)])
def test_ge11_profit_chart_adds_up(sales, cost, expenses, cancelled):
    net = sales - cost - expenses - cancelled
    data = {'period': {'start': None, 'end': None}, 'completed_orders': 1 if sales else 0,
            'completed_sales_cop': sales, 'product_cost_cop': cost, 'operating_expenses_cop': expenses,
            'cancellation_costs_cop': cancelled, 'net_profit_cop': net, 'net_margin_pct': None}
    spec = show.compose('¿Cuál fue la utilidad?', [{'tool': 'resumen_negocio', 'data': data}])['chart']
    first, *spent, last = spec['values']
    assert first - sum(spent) == last == net


@pytest.mark.parametrize('customers, frequency', [(1, 2.0), (7, 34.4), (100, 1.0), (3, 5.5)])
def test_ge12_segment_figures_are_called_averages(customers, frequency):
    data = {'status': 'ok', 'customers_analyzed': customers, 'segments': [
        {'label': 'Perfil', 'revenue_cop': 1000, 'revenue_pct': 100.0, 'customers': customers,
         'frequency': frequency, 'avg_ticket': 1000}]}
    detail = show.compose('Perfiles de clientes', [{'tool': 'segmentar_clientes', 'data': data}])['detail']
    assert 'en promedio' in detail and show.number(frequency) in detail


@pytest.mark.parametrize('value', ['2026-13-45', '2026-02-30', '2026-00-10', '9999-99-99'])
def test_ge13_impossible_dates_are_ignored(value):
    assert _clean_date(value) is None
