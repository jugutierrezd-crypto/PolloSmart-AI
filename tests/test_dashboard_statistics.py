"""Statistics through the dashboard, using only isolated fixture databases."""
import csv
import io
import json
from datetime import date

import pyarrow as pa
import pytest

from app.database.sqlite import transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from test_dashboard_reporting import FALLBACK, TODAY, reporting, render, snapshot, values


@pytest.fixture
def statistics(reporting, monkeypatch):
    from dashboard.views import reports

    downloads = []
    original = reports.st.download_button

    def capture(label, data, **kwargs):
        downloads.append(list(csv.DictReader(io.StringIO(data))))
        return original(label, data, **kwargs)

    monkeypatch.setattr(reports.st, 'download_button', capture)
    return reporting, downloads


def charts(app):
    assert not app.exception
    result = {}
    for chart in app.get('vega_lite_chart'):
        spec = json.loads(chart.proto.spec)
        result[spec['title']] = (spec['encoding'], pa.ipc.open_stream(chart.proto.data.data).read_all().to_pylist())
    return result


@pytest.mark.parametrize(('category', 'expected'), [
    ('Ventas', [('Totales de ventas y pagos', 'Valor (COP)'), ('Ventas y pagos', 'Valor (COP)'),
                ('Ventas y pagos · Anterior', 'Valor (COP)')]),
    ('Rentabilidad', [('Rentabilidad', 'Valor (COP)')]),
    ('Productos', [('Más vendidos', 'Unidades'), ('Demanda por hora', 'Unidades'),
                   ('Más vendidos · Anterior', 'Unidades'), ('Demanda por hora · Anterior', 'Unidades')]),
    ('Cancelaciones', [('Pedidos cancelados', 'Valor (pedidos)'),
                       ('Montos de cancelación', 'Valor (COP)')]),
])
def test_statistics_compact_chart_titles_keep_units(statistics, category, expected):
    (path, restaurant, order), _ = statistics
    order('selected', completed='2026-05-18 05:00:00')
    order('prior', completed='2026-05-18 04:59:59')
    cancelled = order('cancelled')
    restaurant.cancel_order(cancelled, 'Sintético', 'administrador')
    with transaction(path) as db:
        db.execute("UPDATE cancellations SET cancelled_at = '2026-05-18 12:00:00'")

    app = render(path, 'reports(path, finance=True)')
    app.radio(key='statistics-category').set_value(category).run()

    specs = charts(app)
    assert list(specs) == [title for title, _ in expected]
    for title, unit_label in expected:
        encoding, _ = specs[title]
        assert unit_label in {encoding[channel]['field'] for channel in ('x', 'y', 'color')
                              if channel in encoding}


def test_sales_comparison_and_csv_follow_filters(statistics):
    (path, restaurant, order), downloads = statistics
    order('custom-prior', completed='2026-05-16 05:00:00', quantity=3)
    order('prior', completed='2026-05-18 04:59:59')
    order('current', completed='2026-05-18 05:00:00', quantity=2)
    active = order('active')
    restaurant.register_payment(active, 'Efectivo', 1234)
    restaurant.register_payment(active, 'Efectivo', 500, status='PENDIENTE')
    with transaction(path) as db:
        db.execute("UPDATE payments SET created_at = '2026-05-19 04:59:59'")
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    assert app.radio(key='statistics-category').options == ['Ventas', 'Rentabilidad', 'Productos', 'Cancelaciones']
    assert 'Datos reales de la base de datos SQLite · Hora de Bogotá.' in values(app.caption)
    assert any('No se suman' in line for line in values(app.caption))
    encoding, daily = charts(app)['Ventas y pagos']
    assert encoding['x']['field'] == 'Fecha (Bogotá)'
    assert encoding['y']['field'] == 'Valor (COP)'
    assert encoding['shape']['field'] == 'Indicador'
    assert daily == [
        {'Fecha (Bogotá)': '2026-05-18', 'Indicador': 'Ventas completadas', 'Valor (COP)': 24690},
        {'Fecha (Bogotá)': '2026-05-18', 'Indicador': 'Pagos recibidos', 'Valor (COP)': 1234},
    ]
    _, comparison = charts(app)['Totales de ventas y pagos']
    assert [row['Valor (COP)'] for row in comparison] == [24690, 1234, 12345, 0]
    assert [caption.value for caption in app.caption
            if caption.value.startswith(('Período seleccionado:', 'Período anterior:'))] == [
        'Período seleccionado: 18/05/2026 al 18/05/2026',
        'Período anterior: 17/05/2026 al 17/05/2026',
    ]
    table, = [t for t in app.table if t.value.to_dict('records') == comparison]
    metric_columns = [c for c in app.get('column') if table in c.get('table')]
    assert len(metric_columns) == 1 and not metric_columns[0].get('vega_lite_chart')
    assert all(row['origen'] == 'SQLite (datos reales)' and row['vista'] == 'Ventas' for row in downloads[-1])
    assert [(row['indicador'], row['unidad'], row['valor']) for row in downloads[-1][:4]] == [
        ('Ventas completadas', 'COP', '24690'), ('Pagos recibidos', 'COP', '1234'),
        ('Ventas completadas', 'COP', '12345'), ('Pagos recibidos', 'COP', '0'),
    ]
    app.selectbox[0].set_value('Rango personalizado').run()
    app.date_input[0].set_value(date(2026, 5, 17))
    app.date_input[1].set_value(date(2026, 5, 18)).run()
    assert {(row['desde'], row['hasta']) for row in downloads[-1]} == {
        ('2026-05-17', '2026-05-18'), ('2026-05-15', '2026-05-16'),
    }
    app.checkbox(key='statistics-compare').uncheck().run()
    assert 'Totales de ventas y pagos' not in charts(app)
    assert {row['periodo'] for row in downloads[-1]} == {'Seleccionado'}
    count = len(downloads)
    app.date_input[0].set_value(date(2026, 5, 19)).run()
    assert values(app.warning) == ['La fecha inicial debe ser anterior o igual a la final.']
    assert not app.get('download_button') and len(downloads) == count
    assert snapshot(path) == before


def test_products_ranking_and_bogota_heatmap(statistics):
    (path, _, order), downloads = statistics
    other = Catalog(path).create_product(sku='second', name='=Texto reservado', description='Privado',
                                         category='Pruebas', price=100, cost=1, chicken_quarters=0)
    primary = next(row['id'] for row in Catalog(path).list_products() if row['sku'] == 'report-test')
    order('previous', quantity=5, completed='2026-05-11 05:00:00')
    order('monday', quantity=2, completed='2026-05-18 05:00:00')
    order('late', quantity=3, completed='2026-05-19 04:59:59', product_id=other)
    order('outside', quantity=9, completed='2026-05-19 05:00:00', product_id=other)
    order('not sold', quantity=7)
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    app.radio(key='statistics-category').set_value('Productos').run()
    app.selectbox[0].set_value('Últimos siete días').run()
    encoding, ranking = charts(app)['Más vendidos']
    assert encoding['x']['field'] == 'Unidades'
    assert ranking == [{'Producto': '=Texto reservado', 'Unidades': 3},
                       {'Producto': 'Producto sintético', 'Unidades': 2}]
    encoding, heat = charts(app)['Demanda por hora']
    assert encoding['x']['field'] == 'Día' and encoding['y']['field'] == 'Hora (Bogotá)'
    assert len(heat) == 168
    assert [row for row in heat if row['Unidades']] == [
        {'Día': 'Lunes', 'Hora (Bogotá)': '00:00', 'Unidades': 2},
        {'Día': 'Lunes', 'Hora (Bogotá)': '23:00', 'Unidades': 3},
    ]
    payload = downloads[-1]
    assert {row['vista'] for row in payload} == {'Productos'}
    assert {(row['periodo'], row['grupo'], row['valor']) for row in payload if row['serie'] == 'Ranking'} == {
        ('Seleccionado', str(primary), '2'), ('Seleccionado', str(other), '3'), ('Anterior', str(primary), '5'),
    }
    previous_encoding, _ = charts(app)['Demanda por hora · Anterior']
    assert encoding['color']['scale']['domain'] == previous_encoding['color']['scale']['domain'] == [0, 5]
    assert not any(secret in str(payload) for secret in ('Texto reservado', 'Privado', 'Dirección', 'Cliente', '3000000000'))
    assert snapshot(path) == before


def test_ranked_labels_survive_literal_id_suffix_collision(statistics):
    (path, _, order), downloads = statistics
    catalog = Catalog(path)

    def create(sku, name):
        return catalog.create_product(sku=sku, name=name, description='', category='Pruebas',
                                      price=100, cost=1, chicken_quarters=0)

    first = create('duplicate-one', 'Combo')
    second = create('duplicate-two', 'Combo')
    literal_name = f'Combo (#{first})'
    literal = create('literal', literal_name)
    for product, quantity in ((first, 3), (second, 2), (literal, 1)):
        order(f'current-{product}', product_id=product, quantity=quantity, completed='2026-05-18 05:00:00')
    order('prior-first', product_id=first, completed='2026-05-18 04:59:59')
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    app.radio(key='statistics-category').set_value('Productos').run()
    encoding, ranking = charts(app)['Más vendidos']
    labels = [row['Producto'] for row in ranking]
    assert len(set(labels)) == 3, labels
    assert [row['Unidades'] for row in ranking] == [3, 2, 1]
    assert f'#{first}' in labels[0] and labels[0] != literal_name
    assert labels[1:] == [f'Combo (#{second})', literal_name]
    assert encoding['y']['sort'] == labels
    _, previous = charts(app)['Más vendidos · Anterior']
    assert previous == [{'Producto': labels[0], 'Unidades': 1}]
    assert app.table[0].value.to_dict('records') == ranking
    legacy_rankings = [trace['y'] for chart in app.get('plotly_chart')
                       for trace in json.loads(chart.proto.spec)['data']
                       if trace.get('orientation') == 'h']
    assert legacy_rankings == [labels]
    assert {(r['periodo'], r['grupo'], r['valor']) for r in downloads[-1] if r['serie'] == 'Ranking'} == {
        ('Seleccionado', str(first), '3'), ('Seleccionado', str(second), '2'),
        ('Seleccionado', str(literal), '1'), ('Anterior', str(first), '1'),
    }
    assert 'Combo' not in str(downloads[-1])
    assert snapshot(path) == before


def test_product_fallback_bins_straddle_bogota_midnight_and_reject_reversed_range(statistics):
    (path, _, order), downloads = statistics
    previous = order('previous', quantity=2, created='2026-05-18 04:59:59', completed='2026-05-19 12:00:00')
    current = order('current', quantity=3, created='2026-05-18 05:00:00', completed='2026-05-19 12:00:00')
    with transaction(path) as db:
        db.execute("DELETE FROM order_history WHERE new_status = 'COMPLETADO' AND order_id IN (?, ?)",
                   (previous, current))
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    app.radio(key='statistics-category').set_value('Productos').run()
    title = 'Demanda por hora'
    _, selected = charts(app)[title]
    _, prior = charts(app)[title + ' · Anterior']
    assert [row for row in selected if row['Unidades']] == [{'Día': 'Lunes', 'Hora (Bogotá)': '00:00', 'Unidades': 3}]
    assert [row for row in prior if row['Unidades']] == [{'Día': 'Domingo', 'Hora (Bogotá)': '23:00', 'Unidades': 2}]
    assert {f'{period}: {FALLBACK}' for period in ('Seleccionado', 'Anterior')} <= set(values(app.caption))
    assert {(r['periodo'], r['grupo'], r['valor']) for r in downloads[-1]
            if r['serie'] == 'Demanda' and r['valor'] != '0'} == {
        ('Seleccionado', 'Lunes 00:00', '3'), ('Anterior', 'Domingo 23:00', '2'),
    }
    app.selectbox[0].set_value('Rango personalizado').run()
    count = len(downloads)
    app.date_input[0].set_value(date(2026, 5, 19)).run()
    assert values(app.warning) == ['La fecha inicial debe ser anterior o igual a la final.']
    assert not any(FALLBACK in caption for caption in values(app.caption))
    assert not charts(app) and not app.get('download_button') and len(downloads) == count
    app.date_input[0].set_value(TODAY).run()
    app.radio(key='statistics-category').set_value('Productos').run()
    assert charts(app)[title][1] == selected and charts(app)[title + ' · Anterior'][1] == prior
    assert snapshot(path) == before


def test_reversing_custom_range_preserves_category_and_comparison(statistics):
    (path, _, order), downloads = statistics
    order('selected', quantity=3, completed='2026-05-18 05:00:00')
    order('previous', quantity=2, completed='2026-05-16 05:00:00')
    before = path.read_bytes()
    app = render(path, 'reports(path, finance=True)')
    start = date(2026, 5, 17)
    app.selectbox[0].set_value('Rango personalizado').run()
    app.date_input[0].set_value(start).run()
    app.radio(key='statistics-category').set_value('Productos').run()
    app.checkbox(key='statistics-compare').uncheck().run()
    expected_charts, expected_export = charts(app), downloads[-1]
    assert 'Más vendidos' in expected_charts
    assert {row['periodo'] for row in expected_export} == {'Seleccionado'}
    count = len(downloads)

    app.date_input[0].set_value(date(2026, 5, 19)).run()
    assert values(app.warning) == ['La fecha inicial debe ser anterior o igual a la final.']
    assert not charts(app) and not app.get('download_button') and len(downloads) == count
    assert path.read_bytes() == before

    app.date_input[0].set_value(start).run()
    assert (app.radio(key='statistics-category').value, app.checkbox(key='statistics-compare').value) == ('Productos', False)
    assert app.selectbox[0].value == 'Rango personalizado'
    assert values(app.date_input[:2]) == [start, TODAY]
    assert not app.warning and charts(app) == expected_charts
    assert len(downloads) == count + 1 and downloads[-1] == expected_export
    assert path.read_bytes() == before


def test_empty_incomplete_and_cancellation_views(statistics):
    (path, restaurant, order), downloads = statistics
    app = render(path, 'reports(path, finance=True)')
    for category in ('Ventas', 'Rentabilidad', 'Productos', 'Cancelaciones'):
        app.radio(key='statistics-category').set_value(category).run()
        assert charts(app) == {}
        assert 'No hay registros para esta vista en los períodos consultados.' in values(app.info)
        assert not app.get('download_button')
    sale = order('missing', completed='2026-05-18 05:00:00')
    cancelled = order('cancelled')
    restaurant.register_payment(cancelled, 'Efectivo', 1200)
    restaurant.cancel_order(cancelled, 'Reserva privada', 'administrador', incurred_cost=850, refunded=500)
    with transaction(path) as db:
        db.execute('DELETE FROM order_items WHERE order_id = ?', (sale,))
        db.execute("UPDATE cancellations SET cancelled_at = '2026-05-18 12:00:00'")
    before = snapshot(path)
    app.run()
    _, counts = charts(app)['Pedidos cancelados']
    assert [row['Valor (pedidos)'] for row in counts] == [1]
    assert {row['indicador']: row['valor'] for row in downloads[-1] if row['periodo'] == 'Seleccionado'} == {
        'Pedidos cancelados': '1', 'Valor de pedidos cancelados': '12345',
        'Costos incurridos': '850', 'Reembolsos registrados': '500',
    }
    app.radio(key='statistics-category').set_value('Rentabilidad').run()
    assert any('líneas históricas incompletas' in warning for warning in values(app.warning))
    assert not any(row['indicador'] in ('Utilidad bruta', 'Utilidad neta estimada', 'Costos directos') for row in downloads[-1])
    app.radio(key='statistics-category').set_value('Productos').run()
    assert not charts(app) and not app.get('download_button')
    assert snapshot(path) == before


def test_profitability_comparison_uses_historical_costs_and_keeps_cash_separate(statistics):
    (path, restaurant, order), downloads = statistics
    order('sale', completed='2026-05-18 05:00:00')
    cancelled = order('cancelled')
    restaurant.register_payment(cancelled, 'Efectivo', 1200)
    restaurant.cancel_order(cancelled, 'Privado', 'administrador', incurred_cost=850, refunded=500)
    with transaction(path) as db:
        db.execute("UPDATE cancellations SET cancelled_at = '2026-05-18 12:00:00'")
        db.execute("UPDATE payments SET created_at = '2026-05-18 12:00:00'")
    analytics = Analytics(path)
    analytics.register_expense(TODAY, 'Servicios', 'Nota interna', 100)
    analytics.register_expense(date(2026, 5, 17), 'Servicios', 'Nota interna', 250)
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    app.radio(key='statistics-category').set_value('Rentabilidad').run()
    encoding, points = charts(app)['Rentabilidad']
    assert encoding['x']['field'] == 'Valor (COP)'
    assert {(p['Período'], p['Indicador']): p['Valor (COP)'] for p in points} == {
        ('Seleccionado', 'Costos directos'): 4567,
        ('Seleccionado', 'Gastos registrados'): 100,
        ('Seleccionado', 'Costos incurridos por cancelación'): 850,
        ('Seleccionado', 'Utilidad bruta'): 7778,
        ('Seleccionado', 'Utilidad neta estimada'): 6828,
        ('Anterior', 'Costos directos'): 0,
        ('Anterior', 'Gastos registrados'): 250,
        ('Anterior', 'Costos incurridos por cancelación'): 0,
        ('Anterior', 'Utilidad neta estimada'): -250,
    }
    assert all(row['unidad'] == 'COP' and row['vista'] == 'Rentabilidad' for row in downloads[-1])
    assert 'Nota interna' not in str(downloads[-1])
    assert snapshot(path) == before
