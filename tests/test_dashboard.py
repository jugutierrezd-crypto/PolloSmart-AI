import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from dashboard.auth import make_password_hash
from dashboard.order_queries import attention_orders, order_page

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
    assert app.chat_input and not app.chat_input[0].disabled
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
    assert app.button(key=f'attention-{pending}').label == f'Ver #{pending} · Solicitud de cancelación pendiente'
    assert '1 pedido requiere atención.' in [caption.value for caption in app.caption]
    assert not any(button.key in (f'attention-{old_waiting}', 'attention-more') for button in app.button)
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
    assert history_states.options == ['Entregado', 'Cancelado', 'Sin confirmar', 'En espera', 'En preparación', 'En camino']
    history_states.set_value(['EN_ESPERA', 'EN_PROCESO', 'ENVIADO']).run()
    assert {b.key for b in app.button if b.key and b.key.startswith('open-')} == {
        f'open-{number}' for number in (old_waiting, waiting, pending, sent)}
    next(button for button in app.button if button.label == 'Preparar CSV sin datos personales').click().run()
    assert not app.exception and app.get('download_button')[0].proto.label == 'Descargar CSV'
    app.multiselect(key='Historial-states').set_value(['BORRADOR']).run()
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [f'open-{draft}']
    assert not app.get('download_button')


def test_attention_queue_is_bounded_and_links_to_filtered_orders(monkeypatch, tmp_path):
    db = tmp_path / 'attention.sqlite3'
    initialize(db)
    service = Restaurant(db)
    customer = service.register_customer('Cliente reservado', 123, '3005550000', 'Dirección reservada')
    monkeypatch.setenv('POLLOSMART_DB', str(db))
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(PASSWORD))
    monkeypatch.delattr(st, 'fragment', raising=False)
    app = AppTest.from_file(str(MAIN), default_timeout=10).run()
    app.text_input[0].set_value(PASSWORD)
    app.button[0].click().run()
    assert not app.exception
    empty = 'No hay pedidos activos que requieran atención.'
    assert empty in [info.value for info in app.info]
    assert not any(button.key and button.key.startswith('attention-') for button in app.button)

    def create(key, confirmed=True):
        number = service.create_order(customer, 'Dirección reservada', key, notes='Nota reservada')
        service.add_product(number, 1, 1)
        if confirmed:
            service.confirm_order(number)
        return number

    tie1, tie2, oldest, boundary, pending = [create(f'attention-{i}') for i in range(5)]
    fresh = create('fresh')
    create('draft', confirmed=False)
    recent = create('recent')
    service.update_status(pending, 'EN_PROCESO', actor='administrador')
    CustomerOrders(service, 0).cancel(123, pending, 'Motivo reservado')
    now = datetime(2025, 1, 10, 18, tzinfo=UTC)
    with transaction(db) as connection:
        connection.executemany("UPDATE order_history SET changed_at = ? WHERE order_id = ? AND new_status = 'EN_ESPERA'",
                               [('2025-01-10 ' + stamp, number) for stamp, number in
                                [('17:00:00', tie1), ('17:00:00', tie2), ('16:00:00', oldest),
                                 ('17:30:00', boundary), ('17:30:01', recent)]])
    expected = [pending, oldest, tie1, tie2, boundary]
    assert attention_orders(db, now, 30) == ([{'id': n, 'pending': n == pending} for n in expected], 5)
    with transaction(db) as connection:
        connection.execute("UPDATE order_history SET changed_at = '2025-01-10 17:40:00' "
                           "WHERE order_id = ? AND new_status = 'EN_ESPERA'", (recent,))
        connection.execute("UPDATE order_history SET changed_at = '2025-01-10 17:35:00' "
                           "WHERE order_id = ? AND new_status = 'EN_ESPERA'", (fresh,))

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2025, 1, 10, 18, tzinfo=UTC).astimezone(tz)

    from dashboard.views import home, orders

    monkeypatch.setattr(home, 'datetime', FixedDateTime)
    monkeypatch.setattr(orders, 'datetime', FixedDateTime)
    app.sidebar.number_input(key='waiting-threshold').set_value(30).run()
    assert empty not in [info.value for info in app.info]
    assert '5 pedidos requieren atención.' in [caption.value for caption in app.caption]
    assert not any(button.key == 'attention-more' for button in app.button)
    with transaction(db) as connection:
        connection.execute("UPDATE order_history SET changed_at = '2025-01-10 17:30:00' "
                           "WHERE order_id = ? AND new_status = 'EN_ESPERA'", (fresh,))
    before = db.read_bytes()
    assert attention_orders(db, now, 30) == ([{'id': n, 'pending': n == pending} for n in expected], 6)
    assert attention_orders(db, now, 30, offset=5) == ([{'id': fresh, 'pending': 0}], 6)
    app.run()
    assert not app.exception
    assert [b.key for b in app.button if b.key and b.key.startswith('attention-')] == [
        *(f'attention-{n}' for n in expected), 'attention-more']
    assert '6 pedidos requieren atención. Se muestran 5; 1 más en Pedidos.' in [c.value for c in app.caption]
    app.button(key='attention-more').click().run()
    assert not app.exception
    assert app.sidebar.radio(key='navigation').value == 'Pedidos'
    assert app.radio(key='Pedidos-scope').value == 'Requieren atención'
    assert [b.key for b in app.button if b.key and b.key.startswith('open-')] == [
        f'open-{n}' for n in [*expected, fresh]]
    assert not any('reservad' in element.value or '3005550000' in element.value for element in app.text)
    assert db.read_bytes() == before


@pytest.mark.parametrize('automatic', [False, True], ids=['manual', 'fragment'])
def test_attention_queue_resets_stale_page(monkeypatch, tmp_path, automatic):
    db = tmp_path / 'stale-attention.sqlite3'
    initialize(db)
    service = Restaurant(db)
    customer = service.register_customer('Cliente sintético', 123, '3005550000', 'Dirección sintética')

    def confirm(key):
        number = service.create_order(customer, 'Dirección sintética', key)
        service.add_product(number, 1, 1)
        service.confirm_order(number)
        return number

    waiting = [confirm(f'waiting-{i}') for i in range(13)]
    with transaction(db) as connection:
        connection.execute("UPDATE order_history SET changed_at = '2025-01-10 17:00:00' "
                           "WHERE new_status = 'EN_ESPERA'")

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2025, 1, 10, 18, tzinfo=UTC).astimezone(tz)

    from dashboard.views import orders

    monkeypatch.setattr(orders, 'datetime', FixedDateTime)
    monkeypatch.setenv('POLLOSMART_DB', str(db))
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(PASSWORD))
    if automatic:
        fragment = st.fragment

        def with_tick(*, run_every):
            def decorate(render):
                @fragment(run_every=run_every)
                def region():
                    # Trigger a real fragment-only rerun without waiting for the timer.
                    st.button('Tick de prueba')
                    render()

                return region

            return decorate

        monkeypatch.setattr(st, 'fragment', with_tick)
    else:
        monkeypatch.delattr(st, 'fragment')
    app = AppTest.from_file(str(MAIN), default_timeout=10).run()
    app.text_input[0].set_value(PASSWORD)
    app.button[0].click().run()
    app.sidebar.radio(key='navigation').set_value('Pedidos').run()
    app.text_input(key='Pedidos-search').set_value('Cliente sintético').run()
    scope = 'Requieren atención'
    app.radio(key='Pedidos-scope').set_value(scope).run()
    page = f'{scope}-position'
    app.number_input(key=page).set_value(2).run()
    app.radio(key='Pedidos-scope').set_value('Pedidos').run()
    assert app.text_input(key='Pedidos-search').value == 'Cliente sintético'
    app.radio(key='Pedidos-scope').set_value(scope).run()

    def visible():
        assert not app.exception and not app.error
        return [b.label for b in app.button if b.key and b.key.startswith('open-')]

    assert app.number_input(key=page).value == 2
    assert visible() == [f'Ver #{waiting[-1]} · Umbral de espera alcanzado']
    assert 'Página 2 · 13 en la cola de atención' in [c.value for c in app.caption]
    for number in waiting[-2:]:
        service.update_status(number, 'EN_PROCESO', actor='administrador')
    pending = confirm('new-priority')
    service.update_status(pending, 'EN_PROCESO', actor='administrador')
    CustomerOrders(service, 0).cancel(123, pending, 'Motivo sintético')

    refresh = 'Tick de prueba' if automatic else 'Actualizar listado'
    before = db.read_bytes()
    next(button for button in app.button if button.label == refresh).click().run()
    assert visible() == [f'Ver #{pending} · Solicitud de cancelación pendiente',
                         *(f'Ver #{number} · Umbral de espera alcanzado' for number in waiting[:-2])]
    assert app.number_input(key=page).value == 1
    captions = [c.value for c in app.caption]
    empty = 'No hay pedidos en esta página de la cola de atención.'
    assert 'Página 1 · 12 en la cola de atención' in captions
    assert empty not in captions and 'Hay más pedidos en la página siguiente.' not in captions
    assert db.read_bytes() == before

    for number in waiting[:-2]:
        service.update_status(number, 'EN_PROCESO', actor='administrador')
    service.resolve_cancellation_request(pending, approve=False)
    before = db.read_bytes()
    app.number_input(key=page).set_value(99).run()
    assert visible() == [] and app.number_input(key=page).value == 1
    assert {'Página 1 · 0 en la cola de atención', empty} <= {c.value for c in app.caption}
    assert db.read_bytes() == before
    app.radio(key='Pedidos-scope').set_value('Pedidos').run()
    assert app.text_input(key='Pedidos-search').value == 'Cliente sintético'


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
