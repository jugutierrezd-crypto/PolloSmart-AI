"""Public reporting and export behavior against synthetic, isolated databases."""
import json
from datetime import date, datetime

import pyarrow as pa
import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.services.restaurant import Restaurant
from dashboard.views import home, orders, reports


TODAY = date(2026, 5, 18)
FALLBACK = 'Sin historial de finalización se usa la fecha de creación del pedido.'


class ReportingClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 5, 18, 12, tzinfo=tz)


@pytest.fixture
def reporting(tmp_path, monkeypatch):
    path = tmp_path / 'reporting.sqlite3'
    initialize(path)
    for view in (home, orders, reports):
        monkeypatch.setattr(view, 'datetime', ReportingClock)
    restaurant = Restaurant(path)
    customer = restaurant.register_customer('Cliente sintético', 123, '3000000000', 'Dirección sintética')
    product = Catalog(path).create_product(sku='report-test', name='Producto sintético', description='',
                                          category='Pruebas', price=12345, cost=4567, chicken_quarters=3)

    def order(key, *, created='2026-05-18 05:00:00', completed=None, quantity=1, product_id=None):
        number = restaurant.create_order(customer, 'Dirección sintética', key)
        restaurant.add_product(number, product_id or product, quantity)
        restaurant.confirm_order(number)
        if completed:
            for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
                restaurant.update_status(number, status, actor='administrador')
        with transaction(path) as db:
            db.execute('UPDATE orders SET created_at = ? WHERE id = ?', (created, number))
            if completed:
                db.execute("UPDATE order_history SET changed_at = ? WHERE order_id = ? AND new_status = 'COMPLETADO'",
                           (completed, number))
        return number

    return path, restaurant, order


def render(path, page):
    # Render the same public view functions used by the authenticated dashboard.
    return AppTest.from_string(f'''
from dashboard.views.home import home
from dashboard.views.orders import orders
from dashboard.views.reports import reports, history_export
from dashboard.ui import alert_settings
path = {str(path)!r}
expiry = float('inf')
if {page.startswith('home(')!r}:
    alert_settings()
{page}
''').run()


def metrics(app):
    assert not app.exception
    return {metric.label: metric.value for metric in app.metric}


def values(elements):
    return [element.value for element in elements]


def snapshot(path):
    with transaction(path, write=False) as db:
        return tuple(db.iterdump())


def test_expenses_only_negative_utility_across_reporting_periods(reporting, subtests):
    path, _, _ = reporting
    analytics = Analytics(path)
    for day, amount in (('2025-12-31', 64), ('2026-01-01', 32), ('2026-05-01', 16),
                        ('2026-05-11', 8), ('2026-05-12', 4), ('2026-05-17', 2),
                        ('2026-05-18', 1), ('2026-05-19', 128)):
        analytics.register_expense(day, 'Servicios', 'Gasto sintético', amount)
    before = snapshot(path)
    assert metrics(render(path, 'home(path, expiry=expiry)')) == {
        'Ventas': '$\u00a00', 'Utilidad estimada': '$\u00a0-1', 'Pedidos activos': '0',
        'Pollos equivalentes vendidos': '0',
    }
    for choice, custom, interval, amount in (
        ('Hoy', None, '18/05/2026 al 18/05/2026', 1),
        ('Ayer', None, '17/05/2026 al 17/05/2026', 2),
        ('Últimos siete días', None, '12/05/2026 al 18/05/2026', 7),
        ('Mes actual', None, '01/05/2026 al 18/05/2026', 31),
        ('Año actual', None, '01/01/2026 al 18/05/2026', 63),
        ('Rango personalizado', (date(2026, 5, 11), date(2026, 5, 12)), '11/05/2026 al 12/05/2026', 12),
        ('Rango personalizado', (date(2026, 5, 12), date(2026, 5, 11)), None, None),
    ):
        with subtests.test(period=choice, custom=custom):
            app = render(path, 'reports(path, finance=True)')
            app.selectbox[0].set_value(choice).run()
            if custom:
                app.date_input[0].set_value(custom[0])
                app.date_input[1].set_value(custom[1]).run()
            shown = metrics(app)
            intervals = [caption for caption in values(app.caption) if caption.endswith('· Bogotá · COP')]
            assert snapshot(path) == before
            if interval is None:
                assert intervals == [] and shown == {}
                assert values(app.warning) == ['La fecha inicial debe ser anterior o igual a la final.']
                assert not app.button and not app.dataframe
            else:
                assert intervals == [f'{interval} · Bogotá · COP']
                assert values(app.warning) == []
                assert {label: shown[label] for label in (
                    'Ventas completadas', 'Gastos registrados', 'Utilidad bruta', 'Utilidad neta estimada',
                    'Margen neto estimado', 'Pagos recibidos', 'Pollos equivalentes', 'Ventas completadas (pedidos)',
                )} == {
                    'Ventas completadas': '$\u00a00', 'Gastos registrados': f'$\u00a0{amount}',
                    'Utilidad bruta': '—', 'Utilidad neta estimada': f'$\u00a0-{amount}',
                    'Margen neto estimado': '—', 'Pagos recibidos': '$\u00a00',
                    'Pollos equivalentes': '0', 'Ventas completadas (pedidos)': '0',
                }
                assert 'No hay ventas ni pagos registrados para el período.' in values(app.caption)
                assert not app.dataframe


def test_cancellation_cost_reduces_profit_once_without_subtracting_refund(reporting):
    path, restaurant, order = reporting
    order('sale', completed='2026-05-18 11:00:00')
    cancelled = order('cancelled')
    restaurant.register_payment(cancelled, 'Efectivo', 1200)
    restaurant.cancel_order(cancelled, 'Motivo sintético', 'administrador', incurred_cost=850, refunded=500)
    with transaction(path) as db:
        db.execute("UPDATE cancellations SET cancelled_at = '2026-05-18 12:00:00'")
        db.execute("UPDATE payments SET created_at = '2026-05-18 11:00:00'")
    Analytics(path).register_expense(TODAY, 'Servicios', 'Gasto sintético', 100)
    before = snapshot(path)
    assert metrics(render(path, 'home(path, expiry=expiry)'))['Utilidad estimada'] == '$\u00a06.828'
    shown = metrics(render(path, 'reports(path, finance=True)'))
    assert shown['Costos directos'] == '$\u00a04.567'
    assert shown['Utilidad bruta'] == '$\u00a07.778'
    assert shown['Utilidad neta estimada'] == '$\u00a06.828'
    assert shown['Pérdida: costos incurridos'] == '$\u00a0850'
    assert shown['Reembolsos registrados'] == '$\u00a0500'
    assert shown['Pagos recibidos'] == '$\u00a01.200'
    assert snapshot(path) == before


def test_received_payment_without_completed_sale_is_not_sales(reporting):
    path, restaurant, order = reporting
    active = order('active')
    restaurant.register_payment(active, 'Efectivo', 1234)
    restaurant.register_payment(active, 'Efectivo', 500, status='PENDIENTE')
    with transaction(path) as db:
        db.execute("UPDATE payments SET created_at = '2026-05-19 04:59:59'")
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    shown = metrics(app)
    assert shown['Pagos recibidos'] == '$\u00a01.234'
    assert shown['Ventas completadas'] == '$\u00a00'
    assert shown['Ventas completadas (pedidos)'] == '0'
    assert shown['Utilidad neta estimada'] == '—'
    assert 'No hay ventas completadas para graficar.' in values(app.info)
    assert app.dataframe[0].value.to_dict('records') == [
        {'Período': '2026-05-18', 'Ventas completadas': '$\u00a00', 'Pagos recibidos': '$\u00a01.234'},
    ]
    assert snapshot(path) == before


def test_overview_sales_chart_uses_exact_cop_and_bogota_hours(reporting):
    path, _, order = reporting
    for key, time, quantity in (('before', '2026-05-18 04:59:59', 1), ('start', '2026-05-18 05:00:00', 1),
                                ('same-hour', '2026-05-18 05:59:59', 2), ('last-hour', '2026-05-19 04:59:59', 1),
                                ('after', '2026-05-19 05:00:00', 1)):
        order(key, completed=time, quantity=quantity)
    before = snapshot(path)
    app = render(path, 'home(path, expiry=expiry)')
    assert metrics(app)['Ventas'] == '$\u00a049.380'
    chart, = app.get('vega_lite_chart')
    spec = json.loads(chart.proto.spec)
    assert spec['encoding']['x']['field'] == 'Hora (Bogotá)'
    assert spec['encoding']['y']['field'] == 'Ventas (COP)'
    dataset, = chart.proto.datasets
    assert pa.ipc.open_stream(dataset.data.data).read_all().to_pylist() == [
        {'Hora (Bogotá)': '00:00', 'Ventas (COP)': 37035},
        {'Hora (Bogotá)': '23:00', 'Ventas (COP)': 12345},
    ]
    assert snapshot(path) == before


def test_incomplete_historical_items_suppress_utility_and_chicken_precision(reporting):
    path, _, order = reporting
    free_product = Catalog(path).create_product(sku='free-test', name='Cortesía sintética', description='',
                                                category='Pruebas', price=0, cost=900, chicken_quarters=2)
    missing = order('missing', completed='2026-05-18 11:00:00', product_id=free_product)
    order('intact', completed='2026-05-18 11:00:00')
    with transaction(path) as db:
        db.execute('DELETE FROM order_items WHERE order_id = ?', (missing,))
    before = snapshot(path)
    assert Analytics(path).report(TODAY, TODAY)['completeness']['incomplete_order_items'] == 1
    app = render(path, 'home(path, expiry=expiry)')
    assert metrics(app)['Utilidad estimada'] == metrics(app)['Pollos equivalentes vendidos'] == '—'
    assert values(app.warning) == ['Hay líneas históricas incompletas. No se muestran la utilidad ni los pollos equivalentes.']
    app = render(path, 'reports(path, finance=True)')
    shown = metrics(app)
    assert shown['Ventas completadas'] == '$\u00a012.345'
    assert shown['Costos directos'] == 'Incompletos'
    assert all(shown[label] == '—' for label in ('Utilidad bruta', 'Utilidad neta estimada', 'Margen neto estimado', 'Pollos equivalentes'))
    assert values(app.warning) == [
        'Hay 1 pedidos completados con líneas ausentes o inconsistentes. La utilidad no puede calcularse por completo.',
    ]
    assert snapshot(path) == before


def test_completion_fallback_caption_and_bogota_creation_date(reporting):
    path, _, order = reporting
    legacy = order('legacy', created='2026-05-19 04:59:59', completed='2026-05-19 11:00:00')
    with transaction(path) as db:
        db.execute("DELETE FROM order_history WHERE order_id = ? AND new_status = 'COMPLETADO'", (legacy,))
    before = snapshot(path)
    app = render(path, 'home(path, expiry=expiry)')
    assert metrics(app)['Ventas'] == '$\u00a012.345'
    assert FALLBACK in values(app.caption)
    app = render(path, 'reports(path, finance=True)')
    assert metrics(app)['Ventas completadas'] == '$\u00a012.345'
    assert FALLBACK in values(app.caption)
    app.selectbox[0].set_value('Rango personalizado').run()
    tomorrow = date(2026, 5, 19)
    app.date_input[0].set_value(tomorrow)
    app.date_input[1].set_value(tomorrow).run()
    assert metrics(app)['Ventas completadas'] == '$\u00a00'
    assert FALLBACK not in values(app.caption)
    assert snapshot(path) == before


def test_history_filter_changes_discard_prepared_csv(reporting):
    path, _, order = reporting
    order('sale', completed='2026-05-18 11:00:00')
    before = snapshot(path)
    app = render(path, "orders(path, 'Historial', history_export(path), expiry=expiry)")

    def prepare():
        next(button for button in app.button if button.label == 'Preparar CSV sin datos personales').click().run()
        assert not app.exception
        assert [button.proto.label for button in app.get('download_button')] == ['Descargar CSV']

    prepare()
    app.multiselect(key='Historial-states').set_value(['CANCELADO']).run()
    assert not app.get('download_button')
    app.multiselect(key='Historial-states').set_value(['COMPLETADO', 'CANCELADO']).run()
    assert not app.get('download_button')
    prepare()
    app.text_input(key='Historial-search').set_value('No coincide').run()
    assert not app.get('download_button')
    prepare()
    app.run()
    assert app.get('download_button')
    app.date_input(key='Historial-start').set_value(date(2026, 5, 19)).run()
    assert values(app.warning) == ['La fecha inicial debe ser anterior o igual a la final.']
    assert not app.get('download_button')
    app.date_input(key='Historial-start').set_value(TODAY).run()
    assert not app.get('download_button')
    assert Analytics(path).orders_csv(TODAY, TODAY, statuses=('COMPLETADO', 'CANCELADO')) == (
        'created_date,status,subtotal,delivery_fee,discount,total\n2026-05-18,COMPLETADO,12345,0,0,12345\n'
    )
    assert snapshot(path) == before


def test_history_refresh_discards_prepared_csv_until_explicitly_prepared_again(reporting, monkeypatch):
    path, _, order = reporting
    first = order('first', completed='2026-05-18 11:00:00')
    app = render(path, "orders(path, 'Historial', history_export(path), expiry=expiry)")
    payloads = []
    download_button = reports.st.download_button

    def capture_download(label, data, **kwargs):
        payloads.append(data)
        return download_button(label, data, **kwargs)

    monkeypatch.setattr(reports.st, 'download_button', capture_download)

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception and not app.error and not app.warning

    app.text_input(key='Historial-search').set_value('Cliente').run()
    app.multiselect(key='Historial-states').set_value(['COMPLETADO']).run()
    header = 'created_date,status,subtotal,delivery_fee,discount,total\n'
    row = '2026-05-18,COMPLETADO,12345,0,0,12345\n'
    click('Preparar CSV sin datos personales')
    assert [button.proto.label for button in app.get('download_button')] == ['Descargar CSV']
    assert payloads == [header + row]
    assert [button.label for button in app.button if button.label.startswith('Ver detalle')] == [f'Ver detalle · #{first}']

    click(f'Ver detalle · #{first}')
    assert any(f'Pedido #{first}' in label for label in values(app.subheader))
    assert any('Cliente:' in value for value in values(app.text))
    assert app.get('download_button') and payloads[-1] == header + row
    exports_before_refresh = list(payloads)

    second = order('second', completed='2026-05-18 12:00:00', quantity=2)
    before = snapshot(path)
    click('Actualizar listado')
    assert any(f'Pedido #{first}' in label for label in values(app.subheader))
    assert {button.label for button in app.button if button.label.startswith('Ver detalle')} == {
        f'Ver detalle · #{first}', f'Ver detalle · #{second}',
    }
    assert app.text_input(key='Historial-search').value == 'Cliente'
    assert app.multiselect(key='Historial-states').value == ['COMPLETADO']
    assert values(app.date_input) == [TODAY, TODAY]
    assert app.number_input(key='Historial-position').value == 1
    assert snapshot(path) == before
    assert not app.get('download_button')
    assert payloads == exports_before_refresh
    click('Volver al listado')
    assert not any('Cliente:' in value for value in values(app.text))
    assert not app.get('download_button')

    click('Preparar CSV sin datos personales')
    assert [button.proto.label for button in app.get('download_button')] == ['Descargar CSV']
    received_header, *received_rows = payloads[-1].splitlines(keepends=True)
    assert received_header == header
    assert sorted(received_rows) == [row, '2026-05-18,COMPLETADO,24690,0,0,24690\n']
    assert len(payloads) == len(exports_before_refresh) + 1
    assert snapshot(path) == before


def test_history_manual_refresh_preserves_second_page_and_rebuilds_export(reporting, monkeypatch):
    path, _, order = reporting
    original = [order(f'page-{index}', completed='2026-05-18 11:00:00') for index in range(13)]
    # A different status on the same date must not leak into the listing or CSV.
    order('active')
    app = render(path, "orders(path, 'Historial', history_export(path), expiry=expiry)")
    downloads = []
    download_button = reports.st.download_button

    def capture(label, data, **kwargs):
        downloads.append(data.splitlines())
        return download_button(label, data, **kwargs)

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception and not app.error and not app.warning

    def listing():
        return [button.key for button in app.button if (button.key or '').startswith('open-')]

    monkeypatch.setattr(reports.st, 'download_button', capture)
    app.text_input(key='Historial-search').set_value('Cliente')
    app.multiselect(key='Historial-states').set_value(['COMPLETADO']).run()
    app.number_input(key='Historial-position').set_value(2).run()
    click('Preparar CSV sin datos personales')
    header = 'created_date,status,subtotal,delivery_fee,discount,total'
    row = '2026-05-18,COMPLETADO,12345,0,0,12345'
    assert listing() == [f'open-{original[0]}']
    assert downloads == [[header, *([row] * 13)]]
    assert [button.proto.label for button in app.get('download_button')] == ['Descargar CSV']

    order('external', completed='2026-05-18 12:00:00', quantity=2)
    before = snapshot(path), path.read_bytes()
    click('Actualizar listado')
    assert listing() == [f'open-{original[1]}', f'open-{original[0]}']
    assert app.number_input(key='Historial-position').value == 2
    assert app.text_input(key='Historial-search').value == 'Cliente'
    assert app.multiselect(key='Historial-states').value == ['COMPLETADO']
    assert values(app.date_input) == [TODAY, TODAY]
    assert not app.get('download_button') and len(downloads) == 1
    assert (snapshot(path), path.read_bytes()) == before

    click('Preparar CSV sin datos personales')
    assert [button.proto.label for button in app.get('download_button')] == ['Descargar CSV']
    assert len(downloads) == 2 and downloads[-1][0] == header
    assert sorted(downloads[-1][1:]) == sorted([row] * 13 + ['2026-05-18,COMPLETADO,24690,0,0,24690'])
    assert (snapshot(path), path.read_bytes()) == before


def test_expense_form_persists_one_expense_without_order_side_effects(reporting):
    path, restaurant, order = reporting
    number = order('active')
    history = restaurant.history(number)
    before = snapshot(path)
    app = render(path, 'reports(path, finance=True)')
    assert metrics(app)['Gastos registrados'] == '$\u00a00'
    next(button for button in app.button if button.label == 'Guardar gasto').click().run()
    assert values(app.error) == ['Ingresá una fecha, una categoría, una descripción y un valor positivo.']
    assert snapshot(path) == before
    next(field for field in app.number_input if field.label == 'Valor (COP)').set_value(1100)
    next(field for field in app.text_input if field.label == 'Categoría').set_value('Servicios')
    next(field for field in app.text_input if field.label == 'Descripción').set_value('Agua sintética')
    next(button for button in app.button if button.label == 'Guardar gasto').click().run()
    assert values(app.success) == ['Gasto registrado.']
    assert metrics(app)['Gastos registrados'] == '$\u00a01.100'
    assert metrics(app)['Utilidad neta estimada'] == '$\u00a0-1.100'
    app.run()
    assert not app.success and not app.error
    assert metrics(app)['Gastos registrados'] == '$\u00a01.100'
    assert restaurant.get_expense(1) == dict(id=1, date=TODAY.isoformat(), category='Servicios',
                                            description='Agua sintética', amount=1100)
    assert restaurant.history(number) == history
    after = snapshot(path)
    assert [line for line in after if line not in before] == [
        'INSERT INTO "expenses" VALUES(1,\'2026-05-18\',\'Servicios\',\'Agua sintética\',1100);',
    ]
    assert all(line in after for line in before)
