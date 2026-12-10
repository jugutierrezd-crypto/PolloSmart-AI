"""Clarity and charts anchor: 100 tests and 50 subtests. Offline, on a FICTITIOUS demo database."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from app.agents.admin import presentation as show
from app.agents.admin.mining_assistant import AdminMiningAssistant
from app.agents.guardrails import CLARITY
from app.database.sqlite import initialize
from scripts.seed_demo import seed

TOOLS = ('predecir_demanda', 'segmentar_clientes', 'patrones_de_compra', 'resumen_mensual', 'resumen_negocio')


class Model:
    """Simulated model: calls the given tools and writes whatever text we tell it to."""

    def __init__(self, tools, calls, text):
        self.tools, self.calls, self.text = {t.name: t for t in tools}, calls, text

    def invoke(self, _payload):
        for name in self.calls:
            self.tools[name].invoke({})
        return {'output': self.text}


def assistant(path, calls=TOOLS, text='Listo, ahí van las ventas.'):
    return AdminMiningAssistant(path, direct=False,  # Test the model path, not the rule-based shortcut.
                                executor_factory=lambda tools, _p: Model(tools, calls, text))


@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    path = tmp_path_factory.mktemp('clarity') / 'demo.sqlite3'
    seed(path, days=90, end=date(2026, 11, 30), weekday_orders=6, weekend_orders=10, customers=36,
         profile='realistic', seed_value=2026)
    return path


@pytest.fixture(scope='module')
def trace(demo):
    return assistant(demo).ask('¿Cómo va el negocio?')['trace']


@pytest.fixture(scope='module')
def empty(tmp_path_factory):
    path = tmp_path_factory.mktemp('clarity_empty') / 'empty.sqlite3'
    initialize(path)
    return assistant(path).ask('¿Cómo va el negocio?')['trace']


def scalar(path, sql):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchone()[0]


@pytest.mark.parametrize('value, text', [(0, '0'), (7, '7'), (999, '999'), (1000, '1.000'), (1234567, '1.234.567'),
                                         (12.5, '12,5'), (8.0, '8'), (1234.56, '1.234,6')])
def test_number_format(value, text):
    assert show.number(value) == text


@pytest.mark.parametrize('value, text', [(0, '$0'), (500, '$500'), (39000, '$39.000'), (1250000, '$1.250.000'),
                                         (-45000, '-$45.000'), (999.6, '$1.000'), (10**9, '$1.000.000.000')])
def test_cop_format(value, text):
    assert show.cop(value) == text


@pytest.mark.parametrize('value, text', [('2026-11-30', '30 nov 2026'), ('2026-01-01', '1 ene 2026'),
                                         (None, 'sin fecha'), ('2026-09-05 12:00:00', '5 sep 2026')])
def test_dates_are_readable(value, text):
    assert show.day(value) == text


@pytest.mark.parametrize('shape, values, kind', [
    ('tendencia', [], 'none'), ('comparacion', [], 'none'), ('ranking', [5], 'card'), ('tendencia', [5], 'card'),
    ('tendencia', [1, 2], 'line'), ('tendencia', list(range(500)), 'line'), ('comparacion', [1, 2], 'bar'),
    ('ranking', [3, 2, 1], 'barh'), ('composicion', [1, 2], 'pie'), ('composicion', [1, 2, 3, 4], 'pie'),
    ('composicion', [1, 2, 3, 4, 5], 'barh'), ('composicion', [5, -1], 'barh'), ('composicion', [0, 0], 'barh'),
    ('comparacion', [-5, 5], 'bar')])
def test_chart_type_is_deterministic(shape, values, kind):
    assert show.choose_chart(shape, values) == kind


@pytest.mark.parametrize('size, shown', [(1, 1), (10, 10), (11, 10), (40, 10)])
def test_rankings_show_at_most_ten_and_add_up_the_rest(size, shown):
    labels, values = show.top_with_others([f'p{i}' for i in range(size)], list(range(1, size + 1)))
    assert len(labels) == shown and sum(values) == size * (size + 1) // 2
    assert ('Otros' in labels) is (size > 10)


@pytest.mark.parametrize('shape, labels, values, kind', [
    ('tendencia', [], [], None), ('comparacion', ['a'], [0], 'card'), ('comparacion', ['a', 'b'], [0, 0], None),
    ('comparacion', ['a', 'b'], [0, 3], 'bar'), ('comparacion', ['Ventas', 'Neta'], [10, -4], 'bar'),
    ('ranking', ['a'], [3], 'card'), ('tendencia', [str(i) for i in range(200)], list(range(200)), 'line'),
    ('composicion', ['a', 'b', 'c'], [1, 0, 0], 'pie'), ('composicion', ['a', 'b'], [0, 0], None)])
def test_empty_single_zero_and_negative_data(shape, labels, values, kind):
    spec = show.chart(shape, 'Título', labels, values, unit='COP', axis='Eje')
    assert (spec and spec['kind']) == kind


def spec_of(kind):
    shape = {'line': 'tendencia', 'bar': 'comparacion', 'barh': 'ranking', 'pie': 'composicion'}[kind]
    return show.chart(shape, 'Las ventas subieron frente al mes anterior en todo el local',
                      ['Costo de productos', 'Gastos', 'Cancelaciones'], [3_000_000, 1000, 500], unit='COP',
                      axis='Concepto')


@pytest.mark.parametrize('kind, trace_type', [('line', 'scatter'), ('bar', 'bar'), ('barh', 'bar'), ('pie', 'pie')])
def test_figure_type_has_no_3d(kind, trace_type):
    figure = show.build_figure(spec_of(kind))
    assert figure.data[0].type == trace_type and len(figure.data) == 1


@pytest.mark.parametrize('kind', ['line', 'bar', 'barh', 'pie'])
def test_figure_is_readable_on_a_phone(kind):
    figure = show.build_figure(spec_of(kind))
    title = figure.layout.title.text
    assert figure.layout.width is None and 320 <= figure.layout.height <= 600
    assert all(len(line) <= 38 for line in title.split('<br>')) and figure.layout.font.size >= 12
    assert figure.layout.margin.l <= 20 and figure.layout.margin.r <= 20


@pytest.mark.parametrize('kind', ['line', 'bar', 'barh'])
def test_axes_have_names_and_units(kind):
    figure = show.build_figure(spec_of(kind))
    names = {figure.layout.xaxis.title.text, figure.layout.yaxis.title.text}
    assert names == {'Concepto', 'COP'}


def test_pie_does_not_depend_on_color_alone():
    pie = show.build_figure(spec_of('pie')).data[0]
    assert pie.textinfo == 'label+percent' and len(set(pie.marker.pattern.shape)) == 3


@pytest.mark.parametrize('question, tool, kind', [
    ('¿Cuántos pedidos se esperan el próximo mes?', 'predecir_demanda', 'bar'),
    ('¿Qué ventas se pronostican?', 'predecir_demanda', 'bar'),
    ('¿Cómo evolucionaron las ventas mes a mes?', 'resumen_mensual', 'line'),
    ('Mostrame la tendencia de pedidos', 'resumen_mensual', 'line'),
    ('¿Qué perfiles de clientes tenemos?', 'segmentar_clientes', 'barh'),
    ('¿Qué productos se compran juntos?', 'patrones_de_compra', 'barh'),
    ('¿Qué producto se vende más?', 'resumen_negocio', 'barh'),
    ('¿Cuáles son los productos más rentables?', 'resumen_negocio', 'barh'),
    ('¿Cuál es la hora pico?', 'resumen_negocio', 'bar'),
    ('¿Cuánto vendimos?', 'resumen_negocio', 'card'),
    ('¿Cuántos pedidos se cancelaron?', 'resumen_negocio', 'card'),
    ('¿Cuánto me deben?', 'resumen_negocio', 'card'),
    ('¿Cuáles fueron los gastos?', 'resumen_negocio', 'card'),
    ('¿En qué se va la plata, en qué costos?', 'resumen_negocio', 'pie'),
    ('¿Cuál fue la utilidad?', 'resumen_negocio', 'bar'),
    ('¿Cuántos pedidos hay en cada estado?', 'resumen_negocio', 'bar')])
def test_question_picks_data_and_chart(trace, question, tool, kind):
    assert show.select_tool(question, [item['tool'] for item in trace]) == tool
    assert show.compose(question, trace)['chart']['kind'] == kind


def values(trace, question):
    return show.compose(question, trace)['chart']['values']


def test_sales_match_an_independent_sum(demo, trace):
    sales = scalar(demo, "SELECT sum(total) FROM orders WHERE status = 'ENVIADO'")
    assert values(trace, '¿Cuánto vendimos?') == [sales]
    assert show.cop(sales) in show.compose('¿Cuánto vendimos?', trace)['answer']


def test_best_seller_matches_an_independent_count(demo, trace):
    best = scalar(demo, '''SELECT sum(i.quantity) FROM order_items i JOIN orders o ON o.id = i.order_id
                           WHERE o.status = 'ENVIADO' GROUP BY i.product_id ORDER BY 1 DESC LIMIT 1''')
    assert max(values(trace, '¿Qué producto se vende más?')) == best


def test_most_profitable_matches_an_independent_margin(demo, trace):
    best = scalar(demo, '''SELECT sum(i.quantity * (i.unit_price - i.unit_cost)) FROM order_items i
                           JOIN orders o ON o.id = i.order_id WHERE o.status = 'ENVIADO'
                           GROUP BY i.product_id ORDER BY 1 DESC LIMIT 1''')
    assert max(values(trace, '¿Qué producto es más rentable?')) == best


def test_expenses_match_an_independent_sum(demo, trace):
    assert values(trace, '¿Cuáles fueron los gastos?') == [scalar(demo, 'SELECT sum(amount) FROM expenses')]


def test_money_due_matches_an_independent_sum(demo, trace):
    due = scalar(demo, '''SELECT sum(o.total - (SELECT coalesce(sum(p.amount), 0) FROM payments p
                 WHERE p.order_id = o.id AND p.status = 'RECIBIDO')) FROM orders o
                 WHERE o.status NOT IN ('BORRADOR', 'CANCELADO') AND o.payment_status IN ('PENDIENTE', 'PARCIAL')''')
    assert values(trace, '¿Cuánto me deben?') == [due]


def test_cancellations_match_an_independent_count(demo, trace):
    total = scalar(demo, '''SELECT count(*) FROM cancellations x WHERE NOT EXISTS (SELECT 1 FROM order_history h
                 WHERE h.order_id = x.order_id AND h.new_status = 'CANCELADO' AND h.old_status = 'BORRADOR')''')
    assert values(trace, '¿Cuántas cancelaciones hubo?') == [total]


def test_net_profit_matches_an_independent_calculation(demo, trace):
    sales = scalar(demo, "SELECT sum(total) FROM orders WHERE status = 'ENVIADO'")
    cost = scalar(demo, '''SELECT sum(i.quantity * i.unit_cost) FROM order_items i JOIN orders o ON o.id = i.order_id
                           WHERE o.status = 'ENVIADO' ''')
    other = scalar(demo, 'SELECT coalesce(sum(amount), 0) FROM expenses') + scalar(demo, '''SELECT
        coalesce(sum(x.incurred_cost), 0) FROM cancellations x WHERE NOT EXISTS (SELECT 1 FROM order_history h
        WHERE h.order_id = x.order_id AND h.new_status = 'CANCELADO' AND h.old_status = 'BORRADOR')''')
    assert values(trace, '¿Cuál fue la utilidad?')[-1] == sales - cost - other


def test_subtests_each_month_matches_an_independent_sum(demo, trace, subtests):
    spec = show.compose('Ventas mes a mes', trace)['chart']
    with closing(sqlite3.connect(demo)) as db:
        expected = dict(db.execute('''SELECT strftime('%Y-%m', datetime((SELECT min(h.changed_at) FROM order_history h
                 WHERE h.order_id = o.id AND h.new_status = 'EN_ESPERA' AND h.old_status IS NOT NULL), '-5 hours')),
                 sum(o.total) FROM orders o WHERE o.status = 'ENVIADO' GROUP BY 1'''))
    assert len(spec['values']) == len(expected) >= 3
    for label, value, key in zip(spec['labels'], spec['values'], sorted(expected)):
        with subtests.test(month=key):
            assert (label, value) == (show.month(key), expected[key])


@pytest.mark.parametrize('question', ['¿Cuántos pedidos se esperan?', 'Ventas mes a mes', 'Perfiles de clientes',
                                      '¿Qué se pide junto?', '¿Cuánto vendimos?'])
def test_empty_database_says_so_instead_of_drawing(empty, question):
    result = show.compose(question, empty)
    assert result['chart'] is None and ('No hay' in result['answer'] or CLARITY['sin_datos'] in result['answer'])


def test_nothing_consulted_means_nothing_to_compose():
    assert show.compose('¿Cuánto vendimos?', []) is None


def test_invented_numbers_from_the_model_are_never_shown(demo):
    result = assistant(demo, ('resumen_negocio',), 'Vendiste $999.999.999, creeme.').ask('¿Cuánto vendimos?')
    assert '999' not in json.dumps({k: result[k] for k in ('answer', 'detail', 'footer', 'chart')})


def test_figures_without_consulting_data_are_withheld(demo):
    result = assistant(demo, (), 'Las ventas fueron $5.000.000.').ask('¿Cuánto vendimos?')
    assert result['answer'] == CLARITY['sin_cifra']


def test_text_without_figures_or_data_is_kept(demo):
    result = assistant(demo, (), 'Podés preguntarme por ventas o gastos.').ask('¿Qué podés analizar del negocio?')
    assert result['answer'] == 'Podés preguntarme por ventas o gastos.'


def test_impossible_date_does_not_break_the_summary(demo):
    class Dates(Model):
        def invoke(self, _payload):
            self.tools['resumen_negocio'].invoke({'fecha_inicio': '2026-13-45', 'fecha_fin': 'ayer'})
            return {'output': 'ok'}

    agent = AdminMiningAssistant(demo, direct=False, executor_factory=lambda tools, _p: Dates(tools, (), ''))
    result = agent.ask('¿Cuánto vendimos?')
    # An invalid period is now rejected: before, it silently answered with all history.
    assert 'La fecha no es válida' in result['answer'] and result['chart'] is None


def test_broken_tool_data_falls_back_to_a_safe_answer(demo, monkeypatch):
    monkeypatch.setattr(show, 'compose', lambda *_: (_ for _ in ()).throw(KeyError('missing')))
    result = assistant(demo, ('resumen_negocio',), 'Vendiste $5.000.000.').ask('¿Cuánto vendimos?')
    assert result['answer'] == CLARITY['sin_cifra']


def view(path, response):
    script = f'''
from pathlib import Path
from dashboard.views.assistant import assistant

assistant(Path({str(path)!r}), runner=lambda path, question: {response!r})
'''
    app = AppTest.from_string(script, default_timeout=30).run()
    return app.chat_input[0].set_value('¿Cuánto vendimos?').run()


@pytest.mark.parametrize('question', ['¿Cómo evolucionaron las ventas mes a mes?', '¿Qué producto se vende más?'])
def test_view_shows_text_then_chart(demo, trace, question):
    app = view(demo, {**show.compose(question, trace), 'trace': []})
    assert not app.exception and len(app.get('plotly_chart')) == 1 and not app.metric
    assert app.chat_message[1].markdown[0].value.startswith(show.compose(question, trace)['answer'][:12])
    assert any(caption.value.startswith('Periodo:') for caption in app.caption)


def test_view_shows_one_number_as_a_big_card(demo, trace):
    app = view(demo, {**show.compose('¿Cuánto vendimos?', trace), 'trace': []})
    assert not app.exception and len(app.metric) == 1 and not app.get('plotly_chart')
    assert app.metric[0].value.startswith('$')


def test_view_keeps_charts_of_earlier_questions(demo, trace):
    app = view(demo, {**show.compose('Ventas mes a mes', trace), 'trace': []})
    app = app.chat_input[0].set_value('¿Y otra vez?').run()
    assert not app.exception and len(app.get('plotly_chart')) == 2


QUESTIONS = ('¿Cuántos pedidos se esperan?', '¿Qué ventas se pronostican?', 'Ventas mes a mes', 'Pedidos mes a mes',
             'Cancelaciones mes a mes', 'Perfiles de clientes', '¿Qué se compra junto?', '¿Hubo días atípicos?',
             '¿Qué producto se vende más?', '¿Qué producto es más rentable?', '¿Cuál es la hora pico?',
             '¿Cuánto vendimos?', '¿Cuántas cancelaciones?', '¿Cuánto falta cobrar?', 'Gastos', 'Costos',
             'Utilidad', 'Pedidos por estado')


def test_subtests_fixed_format_in_every_answer(trace, subtests):
    for question in QUESTIONS:
        with subtests.test(question=question):
            result = show.compose(question, trace)
            footer = result['footer']
            assert all(part in footer for part in ('Periodo:', 'Unidad:', 'Fuente:', 'Ojo:'))
            assert 1 <= len(re.findall(r'[.!?](?:\s|$)', result['answer'])) <= 2 and len(result['answer']) <= 220


def test_subtests_plain_language_and_titles(trace, subtests):
    jargon = re.compile(r'\b(MAE|RMSE|MAPE|R²|PCA|Silhouette|lift|Ridge|K-Means|z-score)\b')
    for question in QUESTIONS:
        with subtests.test(question=question):
            result = show.compose(question, trace)
            text = ' '.join((result['answer'], result['detail'], result['footer']))
            assert not jargon.search(text)
            assert not result['chart'] or len(result['chart']['title']) <= 90


def test_subtests_money_always_uses_thousands_separators(subtests):
    for value in (1000, 5000, 39000, 100000, 999999, 1000000, 12345678, 100000000, -1000, -39000, -2500000):
        with subtests.test(value=value):
            assert re.fullmatch(r'-?\$\d{1,3}(\.\d{3})+', show.cop(value))
