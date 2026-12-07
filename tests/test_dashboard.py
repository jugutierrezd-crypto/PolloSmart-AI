import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from dashboard.auth import make_password_hash
from dashboard.order_queries import order_page

MAIN = Path(__file__).resolve().parents[1] / 'dashboard' / 'main.py'
PASSWORD = 'Ejemplo privado de prueba'


def test_dashboard_auth_gate_and_navigation(monkeypatch, tmp_path):
    db = tmp_path / 'integration.sqlite3'
    monkeypatch.setenv('POLLOSMART_DB', str(db))
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(PASSWORD))
    app = AppTest.from_file(str(MAIN), default_timeout=10).run()
    assert not app.exception and not app.sidebar.radio and not db.exists()
    app.text_input[0].set_value('incorrecta')
    app.button[0].click().run()
    assert app.error and not app.sidebar.radio and not db.exists()
    initialize(db)
    app.session_state['login_available_at'] = 0  # Advance past the local retry cooldown.
    app.text_input[0].set_value(PASSWORD)
    app.button[0].click().run()
    assert not app.exception
    pages = ['Inicio', 'Pedidos', 'Productos', 'Estadísticas', 'Historial', 'Asistente IA']
    assert app.sidebar.radio[0].options == pages
    for page in pages[1:]:
        app.sidebar.radio[0].set_value(page).run()
        assert not app.exception, page
        assert app.title[0].value == page
    assert 'todavía no está conectado' in app.info[0].value
    setup = Restaurant(db)
    customer_id = setup.register_customer('Cliente de prueba', 123, '3000000000', 'Calle de prueba')
    order_id = setup.create_order(customer_id, 'Calle de prueba', 'ui-checkout')
    setup.add_product(order_id, 1, 1)
    setup.confirm_order(order_id)
    app.sidebar.radio[0].set_value('Pedidos').run()
    app.button(key=f'open-{order_id}').click().run()
    before = setup.history(order_id)
    next(button for button in app.button if button.label == 'Iniciar preparación').click().run()
    assert app.error[0].value == 'Confirmá el cambio de estado.'
    assert setup.get_order(order_id)['status'] == 'EN_ESPERA' and setup.history(order_id) == before
    app.checkbox(key=f'confirm-next-{order_id}-EN_ESPERA').check()
    next(button for button in app.button if button.label == 'Iniciar preparación').click().run()
    assert not app.exception and setup.get_order(order_id)['status'] == 'EN_PROCESO'
    before = setup.history(order_id)
    next(button for button in app.button if button.label == 'Cancelar pedido').click().run()
    assert app.error[0].value == 'Confirmá la operación e ingresá el motivo si vas a cancelar.'
    assert setup.get_order(order_id)['status'] == 'EN_PROCESO' and setup.history(order_id) == before
    app.text_area[0].set_value('Motivo administrativo de prueba')
    next(box for box in app.checkbox if box.label == 'Confirmo la operación').check()
    next(button for button in app.button if button.label == 'Cancelar pedido').click().run()
    assert not app.exception and setup.get_order(order_id)['status'] == 'CANCELADO'
    assert setup.get_order(order_id)['cancellation']['reason'] == 'Motivo administrativo de prueba'
    assert not [button for button in app.button if button.key == f'open-{order_id}']
    app.sidebar.radio[0].set_value('Historial').run()
    assert app.button(key=f'open-{order_id}')
    app.sidebar.button[0].click().run()
    assert not app.sidebar.radio and not app.exception


def test_shift_overview_filters_and_private_details(monkeypatch, tmp_path):
    db = tmp_path / 'shift.sqlite3'
    initialize(db)
    service = Restaurant(db)
    customer = service.register_customer('Óscar privado', 123, '3005550000', 'Dirección privada')
    product = Catalog(db).create_product(sku='test-shift', name='Pollo de prueba', description='',
                                         category='Pruebas', price=10000, cost=4000, chicken_quarters=3)

    def create(key, confirmed=True):
        number = service.create_order(customer, 'Dirección privada', key, notes='Nota privada')
        service.add_product(number, product, 2)
        if confirmed:
            service.confirm_order(number)
        return number

    old_waiting, waiting, pending, sent, sold = [create(f'test-{i}') for i in range(5)]
    draft = create('test-draft', confirmed=False)
    for number in (pending, sent, sold):
        service.update_status(number, 'EN_PROCESO', actor='administrador')
    for number in (sent, sold):
        service.update_status(number, 'ENVIADO', actor='administrador')
    service.update_status(sold, 'COMPLETADO', actor='administrador')
    CustomerOrders(service, 0).cancel(123, pending, 'Motivo privado')
    with transaction(db) as connection:
        connection.execute("UPDATE order_history SET changed_at = datetime('now', '-10 minutes') "
                           "WHERE order_id = ? AND new_status = 'EN_ESPERA'", (old_waiting,))

    monkeypatch.setenv('POLLOSMART_DB', str(db))
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(PASSWORD))
    monkeypatch.delattr(st, 'fragment', raising=False)
    app = AppTest.from_file(str(MAIN), default_timeout=10).run()
    app.text_input[0].set_value(PASSWORD)
    app.button[0].click().run()
    assert not app.exception
    assert [(metric.label, metric.value) for metric in app.metric] == [
        ('Ventas', '$\u00a020.000'), ('Utilidad estimada', '$\u00a012.000'),
        ('Pedidos activos', '4'), ('Pollos equivalentes vendidos', '1.5'),
    ]
    assert app.get('vega_lite_chart')
    assert app.button(key=f'attention-{pending}')
    assert not any(button.key == f'attention-{old_waiting}' for button in app.button)
    app.sidebar.number_input(key='waiting-threshold').set_value(5).run()
    assert app.button(key=f'attention-{old_waiting}')
    app.button(key=f'attention-{old_waiting}').click().run()
    assert not app.exception
    assert app.sidebar.radio(key='navigation').value == 'Pedidos'
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [f'open-{old_waiting}']
    assert '2 × Pollo de prueba' in [element.value for element in app.text]
    assert any('Desde la confirmación:' in element.value for element in app.caption)
    assert not any('privad' in element.value or '3005550000' in element.value for element in app.text)
    app.button(key=f'open-{old_waiting}').click().run()
    assert any('Dirección privada' in element.value for element in app.text)
    next(button for button in app.button if button.label == 'Volver al listado').click().run()
    assert app.text_input(key='Pedidos-search').value == f'#{old_waiting}'
    app.text_input(key='Pedidos-search').set_value('oscar').run()
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [
        f'open-{old_waiting}', f'open-{waiting}', f'open-{pending}', f'open-{sent}']
    app.radio(key='Pedidos-scope').set_value('Solicitudes pendientes').run()
    app.text_input(key='Solicitudes pendientes-search').set_value('ÓSCAR').run()
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [f'open-{pending}']
    app.sidebar.radio(key='navigation').set_value('Historial').run()
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [f'open-{sold}']
    history_states = app.multiselect(key='Historial-states')
    assert history_states.value == ['COMPLETADO', 'CANCELADO']
    assert history_states.options == ['Completado', 'Cancelado', 'Borrador', 'En espera', 'En proceso', 'Enviado']
    history_states.set_value(['EN_ESPERA', 'EN_PROCESO', 'ENVIADO']).run()
    assert {b.key for b in app.button if b.key and b.key.startswith('open-')} == {
        f'open-{number}' for number in (old_waiting, waiting, pending, sent)}
    next(button for button in app.button if button.label == 'Preparar CSV sin datos personales').click().run()
    assert not app.exception and app.get('download_button')[0].proto.label == 'Descargar CSV'
    app.multiselect(key='Historial-states').set_value(['BORRADOR']).run()
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [f'open-{draft}']
    assert not app.get('download_button')


def test_telegram_checkout_is_visible_with_local_date_and_search(tmp_path):
    db = tmp_path / 'orders.sqlite3'
    initialize(db)
    bot = CustomerConversation(CustomerOrders(Restaurant(db), 5000))
    session = {}

    async def order():
        for message in ('2 pollos enteros', '/finalizar', 'Óscar', '+57 3011234567',
                        'Calle de prueba', 'Sin observaciones'):
            await bot.respond(123, session, message=message)
        result = await bot.respond(123, session, callback='payment:efectivo')
        await bot.respond(123, session, callback=result.buttons[0][1])
        await bot.respond(456, {}, message='1 pollo entero')

    asyncio.run(order())
    today = datetime.now(ZoneInfo('America/Bogota')).date()
    scope = ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO')
    rows, more = order_page(db, today, today, statuses=scope, search='ÓSCAR')
    assert not more and [(r['display_name'], r['total'], r['status']) for r in rows] == [('Óscar', 83000, 'EN_ESPERA')]
    assert rows[0]['items'][0]['quantity'] == 2
    assert rows[0]['confirmed_at']
    assert len(order_page(db, today, today, statuses=scope)[0]) == 1
    yesterday = today - timedelta(days=1)
    assert order_page(db, yesterday, yesterday, statuses=scope) == ([], False)
    assert order_page(db, today, today, statuses=scope, search="' OR '1'='1") == ([], False)
