"""Existing Productos, checkout catalog, and reporting compatibility."""
from datetime import datetime

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize
from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.tools.customer_tools import CustomerTools
from dashboard.order_queries import BOGOTA
from dashboard.views import home, reports


@pytest.fixture
def catalog_db(tmp_path):
    path = tmp_path / 'catalog.sqlite3'
    initialize(path)
    return path


def render(path, page):
    return AppTest.from_string(f'''
from dashboard.views.home import home
from dashboard.views.products import products
from dashboard.views.reports import reports
from dashboard.ui import alert_settings
path = {str(path)!r}
if {page.startswith('home(')!r}:
    alert_settings()
{page}
''').run()


def widget(widgets, label):
    return next(item for item in widgets if item.label == label)


def submit(app):
    widget(app.button, 'Guardar producto').click().run()
    assert not app.exception


def create_form(app, *, sku='seasonal', name='Especial sintético'):
    for label, value in [('SKU', sku), ('Nombre', name), ('Categoría', 'Especiales')]:
        widget(app.text_input, label).set_value(value)
    widget(app.text_area, 'Descripción').set_value('Descripción sintética')
    widget(app.number_input, 'Precio de venta (COP)').set_value(12000)
    widget(app.number_input, 'Costo directo (COP)').set_value(4500)
    widget(app.number_input, 'Cuartos de pollo por unidad').set_value(2)
    submit(app)


def tools(path):
    return CustomerTools(CustomerOrders(Restaurant(path), delivery_fee=0), 123)


def test_admin_creates_one_product_that_customer_can_add_to_cart(catalog_db):
    catalog = Catalog(catalog_db)
    previous = catalog.list_products()
    customer = tools(catalog_db)
    previous_menu = customer.products()
    app = render(catalog_db, 'products(path)')
    create_form(app)

    assert [notice.value for notice in app.success] == ['Producto guardado.']
    assert not app.error
    *unchanged, product = catalog.list_products()
    assert unchanged == previous
    assert product == dict(id=product['id'], sku='seasonal', name='Especial sintético',
                           description='Descripción sintética', category='Especiales',
                           price=12000, cost=4500, chicken_quarters=2, available=1)
    assert customer.products() == previous_menu + [
        dict(id=product['id'], name='Especial sintético', description='Descripción sintética',
             category='Especiales', price=12000),
    ]
    app.run()
    assert not app.success
    assert catalog.list_products() == previous + [product]
    draft = customer.create_draft()
    assert customer.add_product(draft['id'], product['id'], 2)['total'] == 24000


def test_admin_description_edit_is_reflected_in_customer_catalog(catalog_db):
    catalog = Catalog(catalog_db)
    fields = dict(category='Especiales', price=12000, cost=4500, chicken_quarters=2)
    # Both products used to render as “Especial · Día · carta” in the selector.
    target = catalog.create_product(sku='Día · carta', name='Especial', description='Primera', **fields)
    catalog.create_product(sku='carta', name='Especial · Día', description='Segunda', **fields)
    customer = tools(catalog_db)
    previous_menu = customer.products()
    previous_catalog = catalog.list_products()
    index = next(i for i, row in enumerate(previous_catalog, start=1) if row['id'] == target)
    app = render(catalog_db, 'products(path)')
    app.selectbox[0].select_index(index).run()
    assert widget(app.text_input, 'SKU').value == 'Día · carta'
    description = widget(app.text_area, 'Descripción')
    assert description.value == 'Primera'
    description.set_value('  Nueva descripción sintética  ')
    submit(app)

    assert [notice.value for notice in app.success] == ['Producto guardado.']
    assert not app.error
    expected = 'Nueva descripción sintética'
    for before, after in ((previous_catalog, catalog.list_products()), (previous_menu, customer.products())):
        assert after == [dict(row, description=expected) if row['id'] == target else row for row in before]


def test_admin_rejects_duplicate_sku_inline_without_catalog_changes(catalog_db):
    catalog = Catalog(catalog_db)
    before = catalog.list_products()
    customer = tools(catalog_db)
    menu = customer.products()
    app = render(catalog_db, 'products(path)')
    create_form(app, sku=f" {before[0]['sku']} ")

    assert [message.value for message in app.error] == [
        'No se pudo guardar. Revisá los datos obligatorios y que el SKU no esté repetido.',
    ]
    assert not app.success
    assert widget(app.text_input, 'Nombre').value == 'Especial sintético'
    assert catalog.list_products() == before
    assert customer.products() == menu


def complete_sale(path, monkeypatch, *, price, cost):
    # Anchor both views to the Bogotá day of the real synthetic completion event.
    catalog = Catalog(path)
    product = catalog.create_product(sku='special-sale', name='Especial sintético', description='',
                                     category='Pruebas', price=price, cost=cost, chicken_quarters=2)
    restaurant = Restaurant(path)
    customer = tools(path)
    order = customer.create_draft()['id']
    cart = customer.add_product(order, product, 2)
    customer.confirm_order(order, 'a' * 32, cart,
                           ('Ana', '3000000000', 'Calle sintética', '', 'efectivo'))
    for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
        restaurant.update_status(order, status, actor='administrador')
    day, = Analytics(path).report()['by_date']
    instant = datetime.fromisoformat(day + 'T12:00:00').replace(tzinfo=BOGOTA)

    class SaleClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    for view in (home, reports):
        monkeypatch.setattr(view, 'datetime', SaleClock)
    return product, order


def metrics(path, page):
    app = render(path, page)
    assert not app.exception and not app.warning and not app.error
    return {metric.label: metric.value for metric in app.metric}


def test_catalog_price_and_cost_edits_do_not_restate_home_or_completed_sale(catalog_db, monkeypatch):
    path = catalog_db
    product, order = complete_sale(path, monkeypatch, price=12000, cost=4500)
    restaurant = Restaurant(path)
    before = restaurant.get_order(order), restaurant.history(order)
    line, = before[0]['items']
    assert (line['unit_price'], line['unit_cost'], line['subtotal']) == (12000, 4500, 24000)
    page = 'home(path, expiry=float("inf"))'
    expected = {'Ventas': '$\u00a024.000', 'Utilidad estimada': '$\u00a015.000',
                'Pedidos activos': '0', 'Pollos equivalentes vendidos': '1'}
    assert metrics(path, page) == expected

    Catalog(path).update_product(product, price=15000, cost=6000)

    assert next(row for row in tools(path).products() if row['id'] == product)['price'] == 15000
    assert Catalog(path).get_product(product)['cost'] == 6000
    assert (restaurant.get_order(order), restaurant.history(order)) == before
    assert metrics(path, page) == expected


def test_zero_price_sale_renders_undefined_margins_and_preserves_cost(catalog_db, monkeypatch):
    path = catalog_db
    product, order = complete_sale(path, monkeypatch, price=0, cost=900)
    restaurant = Restaurant(path)
    before = restaurant.get_order(order), restaurant.history(order)
    assert before[0]['total'] == 0
    assert Analytics(path).report()['by_product'][product] == dict(
        quantity=2, item_sales=0, product_cost=1800, chicken_quarters=4)

    app = render(path, 'products(path)')
    assert not app.exception and not app.error
    row, = [row for row in app.dataframe[0].value.to_dict('records') if row['SKU'] == 'special-sale']
    assert (row['Precio'], row['Utilidad unitaria'], row['Margen bruto']) == ('$\u00a00', '$\u00a0-900', '—')
    shown = metrics(path, 'reports(path, finance=True)')
    assert {label: shown[label] for label in (
        'Ventas completadas', 'Ventas completadas (pedidos)', 'Valor promedio por venta', 'Costos directos',
        'Utilidad bruta', 'Utilidad neta estimada', 'Margen neto estimado',
    )} == {
        'Ventas completadas': '$\u00a00', 'Ventas completadas (pedidos)': '1',
        'Valor promedio por venta': '$\u00a00', 'Costos directos': '$\u00a01.800',
        'Utilidad bruta': '$\u00a0-1.800', 'Utilidad neta estimada': '$\u00a0-1.800', 'Margen neto estimado': '—',
    }
    assert (restaurant.get_order(order), restaurant.history(order)) == before
