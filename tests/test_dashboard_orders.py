from datetime import UTC, datetime, timedelta
from itertools import count

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.catalog import Catalog
from app.services.restaurant import Restaurant
from dashboard.order_queries import ACTIVE_STATES, BOGOTA, order_page
from dashboard.views import orders as orders_view

DAY = datetime(2026, 5, 12, 12, tzinfo=BOGOTA).date()
MIDNIGHT = datetime.combine(DAY, datetime.min.time(), BOGOTA)
EMPTY = 'No hay pedidos en esta página con los filtros seleccionados.'
MORE = 'Hay más pedidos en la página siguiente.'


def snapshot(db):
    with transaction(db, write=False) as conn:
        return {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                for table in ('orders', 'order_history', 'payments', 'telegram_outbox',
                              'cancellations', 'cancellation_requests')}


@pytest.fixture
def board(monkeypatch, tmp_path):
    db = tmp_path / 'board.sqlite3'
    initialize(db)
    service = Restaurant(db)
    address = 'Dirección sintética 104'
    customer = service.register_customer('Persona sintética', 123, '3005550114', address)
    product = Catalog(db).create_product(sku='TEST-BOARD', name='Pollo sintético', description='',
                                         category='Pruebas', price=20000, cost=8000, chicken_quarters=4)

    keys = count()

    class Board:
        path = db
        now = MIDNIGHT + timedelta(hours=12)
        before = None

        def create(self, *, created=MIDNIGHT, confirmed=MIDNIGHT, state='EN_ESPERA', method='efectivo',
                   cancellation_reason='Problema de inventario'):
            order = service.create_order(customer, address, f'test-{next(keys)}',
                                         notes='Nota sintética reservada')
            service.add_product(order, product, 1)
            service.confirm_order(order)
            service.register_payment(order, method, 20000)
            if state == 'CANCELADO':
                service.cancel_order(order, cancellation_reason, 'administrador',
                                     incurred_cost=1500, refunded=6000)
            elif state == 'EN_PROCESO':
                service.update_status(order, state, actor='administrador')
            with transaction(db) as conn:
                conn.execute('UPDATE orders SET created_at = ? WHERE id = ?', (stamp(created), order))
                conn.execute("UPDATE order_history SET changed_at = ? WHERE order_id = ? AND new_status = 'EN_ESPERA'",
                             (stamp(confirmed), order))
            return order

        def observe(self):
            self.before = snapshot(db)

        def open(self, page='Pedidos'):
            self.observe()
            monkeypatch.setenv('TEST_BOARD_DB', str(db))
            app = AppTest.from_string('''
import os
from time import monotonic
import streamlit as st
from dashboard.views.orders import orders, preserve_order_filters

page = st.radio('Navegación', ['Pedidos', 'Historial'], key='navigation')
st.number_input('Alerta de espera (min)', min_value=1, value=15, key='waiting-threshold')
st.checkbox('Actualizar automáticamente', value=True, key='auto-refresh')
preserve_order_filters(page)
orders(os.environ['TEST_BOARD_DB'], page, expiry=monotonic() + 3600)
''')
            return navigate(app.run(), page)

    board = Board()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return board.now.astimezone(tz)

    monkeypatch.setattr(orders_view, 'datetime', Clock)
    yield board
    if board.before is not None:
        assert snapshot(db) == board.before


def stamp(value):
    return value.astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S')


def navigate(app, page):
    if app.radio(key='navigation').value != page:
        app.radio(key='navigation').set_value(page).run()
    return app


def ids(app):
    assert not app.exception and not app.error
    return [int(button.key.removeprefix('open-')) for button in app.button
            if button.key and button.key.startswith('open-')]


def captions(app):
    return [caption.value for caption in app.caption]


def test_board_intersects_date_state_and_payment(board):
    board.create(created=MIDNIGHT - timedelta(seconds=1), state='EN_PROCESO', method='transferencia')
    match = board.create(state='EN_PROCESO', method='transferencia')
    board.create(method='transferencia')
    board.create(state='EN_PROCESO')
    app = board.open()
    app.date_input(key='Pedidos-start').set_value(DAY)
    app.multiselect(key='Pedidos-states').set_value(['EN_PROCESO'])
    app.selectbox(key='Pedidos-method').set_value('transferencia').run()
    assert ids(app) == [match]


def test_board_and_list_match_with_stable_confirmation_ties(board):
    later = board.create(confirmed=MIDNIGHT + timedelta(seconds=1))
    first_tie = board.create(created=MIDNIGHT + timedelta(seconds=1))
    second_tie = board.create()
    preparing = board.create(state='EN_PROCESO')
    app = board.open()
    assert ids(app) == [first_tie, second_tie, later, preparing]
    assert [heading.value for heading in app.subheader] == ['○ En espera', '◐ En preparación', '→ En camino']
    app.radio(key='Pedidos-layout').set_value('Lista compacta').run()
    assert ids(app) == [first_tie, second_tie, preparing, later]
    assert not app.subheader


def test_board_page_boundary_at_twelve_then_thirteen(board):
    expected = [board.create() for _ in range(12)]
    app = board.open()
    assert ids(app) == expected and MORE not in captions(app)
    # A new order arrives independently of the dashboard reads.
    assert snapshot(board.path) == board.before
    last = board.create()
    board.observe()
    app.run()
    assert ids(app) == expected and captions(app).count(MORE) == 1
    app.number_input(key='Pedidos-position').set_value(2).run()
    assert ids(app) == [last] and MORE not in captions(app)


def test_board_filter_change_resets_page(board):
    orders = [board.create() for _ in range(13)]
    app = board.open()
    app.number_input(key='Pedidos-position').set_value(2).run()
    assert ids(app) == orders[12:]
    app.text_input(key='Pedidos-search').set_value(f'#{orders[0]}').run()
    assert app.number_input(key='Pedidos-position').value == 1
    assert ids(app) == orders[:1]


def test_board_clear_filters_restores_defaults(board):
    yesterday = DAY - timedelta(days=1)
    expected = [board.create(created=MIDNIGHT - timedelta(days=1)), board.create(state='EN_PROCESO')]
    app = board.open()
    app.date_input(key='Pedidos-start').set_value(DAY)
    app.text_input(key='Pedidos-search').set_value('#9999')
    app.multiselect(key='Pedidos-states').set_value(['EN_PROCESO'])
    app.selectbox(key='Pedidos-method').set_value('efectivo')
    app.radio(key='Pedidos-layout').set_value('Lista compacta').run()
    assert ids(app) == [] and captions(app).count(EMPTY) == 1
    app.number_input(key='Pedidos-position').set_value(2).run()
    next(button for button in app.button if button.label == 'Limpiar filtros').click().run()
    assert (app.date_input(key='Pedidos-start').value, app.date_input(key='Pedidos-end').value) == (yesterday, DAY)
    assert app.text_input(key='Pedidos-search').value == ''
    assert app.multiselect(key='Pedidos-states').value == list(ACTIVE_STATES)
    assert app.selectbox(key='Pedidos-method').value is None
    assert app.radio(key='Pedidos-layout').value == 'Tablero'
    assert app.number_input(key='Pedidos-position').value == 1
    assert ids(app) == expected
    board.now += timedelta(days=1)
    app.run()
    assert app.date_input(key='Pedidos-end').value == DAY + timedelta(days=1)
    assert ids(app) == expected


def test_board_and_history_keep_distinct_filters_and_explicit_range(board):
    active = board.create(created=MIDNIGHT - timedelta(days=1))
    cancelled = board.create(state='CANCELADO')
    app = board.open()
    app.date_input(key='Pedidos-end').set_value(DAY - timedelta(days=1))
    app.text_input(key='Pedidos-search').set_value(f'#{active}').run()
    assert ids(app) == [active]
    navigate(app, 'Historial')
    app.text_input(key='Historial-search').set_value(f'#{cancelled}')
    app.multiselect(key='Historial-states').set_value(['CANCELADO']).run()
    assert ids(app) == [cancelled]
    board.now += timedelta(days=1)
    navigate(app, 'Pedidos')
    assert (app.date_input(key='Pedidos-start').value, app.date_input(key='Pedidos-end').value) == (DAY - timedelta(days=1),) * 2
    assert app.text_input(key='Pedidos-search').value == f'#{active}' and ids(app) == [active]
    navigate(app, 'Historial')
    assert app.text_input(key='Historial-search').value == f'#{cancelled}'
    assert app.multiselect(key='Historial-states').value == ['CANCELADO'] and ids(app) == [cancelled]


def test_history_cancellation_summary_and_private_detail(board):
    cancelled = board.create(state='CANCELADO')
    app = board.open('Historial')
    assert ids(app) == [cancelled]
    assert app.button(key=f'open-{cancelled}').label == f'Ver detalle · #{cancelled}'
    amounts = 'Valor: $\u00a020.000 · Costo incurrido: $\u00a01.500 · Reembolso registrado: $\u00a06.000'
    summary = f'Cancelación: administrador · Motivo disponible en el detalle\n{amounts}'
    assert [line.value for line in app.text] == ['1 × Pollo sintético', summary]
    private = ('Cliente: Persona sintética\nDirección: Dirección sintética 104\n'
               'Teléfono: 3005550114\nObservaciones: Nota sintética reservada')
    listed = [element.value for elements in (app.text, app.caption, app.markdown) for element in elements]
    assert all(token not in value for token in ('Persona sintética', 'Dirección sintética 104',
                                                 '3005550114', 'Nota sintética reservada') for value in listed)
    assert not app.expander
    app.button(key=f'open-{cancelled}').click().run()
    assert ids(app) == [cancelled]
    assert app.subheader[0].value == f'Pedido #{cancelled} · Cancelado'
    assert private in [line.value for line in app.text]
    assert f'Cancelación: Problema de inventario · administrador\n{amounts}' in [line.value for line in app.text]
    assert [expander.label for expander in app.expander] == ['Cambios de estado y pagos']


def test_history_keeps_contact_data_in_cancellation_reason_behind_detail(board):
    phone, address = '3005550198', 'Calle sintética 45 # 7-12'
    reason = f'No se pudo entregar en {address}; llamar al {phone}.'
    cancelled = board.create(state='CANCELADO', cancellation_reason=reason)
    app = board.open('Historial')

    def assert_contact_hidden():
        assert ids(app) == [cancelled]
        visible = [element.value for elements in (app.text, app.caption, app.markdown) for element in elements]
        for token in (phone, address):
            assert not any(token in value for value in visible), f'El listado expuso {token}'

    assert_contact_hidden()
    app.button(key=f'open-{cancelled}').click().run()
    assert ids(app) == [cancelled]
    assert app.subheader[0].value == f'Pedido #{cancelled} · Cancelado'
    assert [line.value.split('\n')[0] for line in app.text if line.value.startswith('Cancelación:')] == [
        'Cancelación: administrador · Motivo disponible en el detalle',
        f'Cancelación: {reason} · administrador',
    ]
    next(button for button in app.button if button.label == 'Volver al listado').click().run()
    assert_contact_hidden()


def test_history_inspector_keeps_page_and_closes_when_list_context_changes(board):
    orders = [board.create(state='CANCELADO') for _ in range(13)]
    app = board.open('Historial')
    app.multiselect(key='Historial-states').set_value(['CANCELADO']).run()
    next(button for button in app.button if button.label == 'Siguiente').click().run()
    first = orders[0]
    assert ids(app) == [first]
    app.button(key=f'open-{first}').click().run()
    assert ids(app) == [first]
    assert any('Cliente: Persona sintética' in line.value for line in app.text)
    next(button for button in app.button if button.label == 'Volver al listado').click().run()
    assert ids(app) == [first]
    assert app.number_input(key='Historial-position').value == 2
    assert app.multiselect(key='Historial-states').value == ['CANCELADO']
    assert not any('Cliente:' in line.value for line in app.text)
    app.button(key=f'open-{first}').click().run()
    app.text_input(key='Historial-search').set_value(f'#{orders[-1]}').run()
    assert ids(app) == [orders[-1]]
    assert app.number_input(key='Historial-position').value == 1
    assert not any('Cliente:' in line.value for line in app.text)
    assert snapshot(board.path) == board.before


def test_order_page_bogota_date_boundaries(board, subtests):
    before = board.create(created=MIDNIGHT - timedelta(seconds=1))
    opening = board.create()
    closing = board.create(created=MIDNIGHT + timedelta(days=1, seconds=-1))
    after = board.create(created=MIDNIGHT + timedelta(days=1))
    previous, following = DAY - timedelta(days=1), DAY + timedelta(days=1)
    board.observe()
    for start, end, expected in (
        (previous, previous, [before]), (DAY, DAY, [closing, opening]), (following, following, [after]),
        (previous, DAY, [closing, opening, before]), (DAY, following, [after, closing, opening]),
        (previous, following, [after, closing, opening, before]), (following, DAY, []),
    ):
        with subtests.test(start=start, end=end):
            rows, more = order_page(board.path, start, end, statuses=ACTIVE_STATES)
            assert ([row['id'] for row in rows], more) == (expected, False)


def test_default_board_rolls_over_at_fragment_midnight(board, monkeypatch):
    current = board.create()
    tomorrow = board.create(created=MIDNIGHT + timedelta(days=1))
    # A button in the real fragment lets AppTest issue a fragment-only rerun
    # without waiting for the browser's periodic timer.
    refresh = orders_view.refresh_region
    refresh_times = []

    def with_pulse(render, **options):
        def pulse():
            refresh_times.append(board.now)
            render()
            st.button('Pulso de prueba', key='test-pulse')

        refresh(pulse, **options)

    monkeypatch.setattr(orders_view, 'refresh_region', with_pulse)
    app = board.open()
    assert ids(app) == [current]
    app.number_input(key='waiting-threshold').set_value(7).run()
    renders_before_midnight = len(refresh_times)
    board.now = MIDNIGHT + timedelta(days=1)
    app.button(key='test-pulse').click().run()
    assert refresh_times[renders_before_midnight:] == [board.now, board.now]
    assert app.date_input(key='Pedidos-end').value == DAY + timedelta(days=1)
    assert ids(app) == [current, tomorrow]
    assert app.number_input(key='waiting-threshold').value == 7
    app.button(key=f'open-{current}').click().run()
    renders_before_detail = len(refresh_times)
    board.now += timedelta(days=1)
    app.text_area[0].set_value('Borrador sin confirmar')
    # AppTest only sends form edits on submission, so exercise the rejected
    # submission and verify that the open form never enters the refresh region.
    next(button for button in app.button if button.label == 'Cancelar pedido').click().run()
    assert not app.exception
    assert [error.value for error in app.error] == ['Confirmá la operación e ingresá el motivo si vas a cancelar.']
    assert app.text_area[0].value == 'Borrador sin confirmar'
    assert app.subheader[0].value == f'Pedido #{current} · En espera'
    assert len(refresh_times) == renders_before_detail
