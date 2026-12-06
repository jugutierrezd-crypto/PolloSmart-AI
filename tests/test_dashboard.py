import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize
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
    for page in ('Pedidos', 'Cancelaciones', 'Productos', 'Finanzas', 'Historial', 'Asistente IA'):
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
    next(button for button in app.button if button.label == 'Pasar a: En preparación').click().run()
    assert not app.exception and setup.get_order(order_id)['status'] == 'EN_PROCESO'
    next(button for button in app.button if button.label == 'Cancelar pedido').click().run()
    assert app.error and setup.get_order(order_id)['status'] == 'EN_PROCESO'
    app.text_area[0].set_value('Motivo administrativo de prueba')
    app.checkbox[0].set_value(True)
    next(button for button in app.button if button.label == 'Cancelar pedido').click().run()
    assert not app.exception and setup.get_order(order_id)['status'] == 'CANCELADO'
    assert setup.get_order(order_id)['cancellation']['reason'] == 'Motivo administrativo de prueba'
    app.sidebar.button[0].click().run()
    assert not app.sidebar.radio and not app.exception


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
