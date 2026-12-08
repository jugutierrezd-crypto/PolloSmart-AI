"""Order actions through the Streamlit UI, with a synthetic persisted outbox."""
import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant

OWNER = 123
REQUEST = 'Cambio de planes'
REASON = 'Inventario insuficiente'
REFUND_ERROR = 'No se pudo guardar. Revisá el estado actual y que el reembolso no exceda lo recibido.'
CONFIRM_ERROR = 'Confirmá la operación e ingresá el motivo si vas a cancelar.'


@pytest.fixture
def restaurant(tmp_path):
    path = tmp_path / 'actions.sqlite3'
    initialize(path)
    return Restaurant(path)


def create_order(restaurant, *, status='EN_ESPERA', pending=False):
    customer = CustomerOrders(restaurant, 0)
    draft = customer.draft(OWNER, create=True)
    order_id = draft['id']
    draft = customer.item(OWNER, order_id, customer.products()[0]['id'], 1, 'add')
    customer.confirm(OWNER, order_id, f'{order_id:032x}', draft,
                     ('Cliente Sintético', '3005550123', 'Calle sintética 1', '', 'efectivo'))
    for step in ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
        if step != 'EN_ESPERA':
            restaurant.update_status(order_id, step, actor='administrador')
        if pending and step == ('ENVIADO' if status == 'ENVIADO' else 'EN_PROCESO'):
            customer.cancel(OWNER, order_id, REQUEST)
        if step == status:
            return order_id
    raise AssertionError(status)


def dashboard(restaurant, *, pending=False):
    app = AppTest.from_string(f'''
from pathlib import Path
from time import monotonic
import streamlit as st
from dashboard.main import clear_order, render
from dashboard.ui import alert_settings
from dashboard.views.orders import preserve_order_filters

page = st.radio('Navegación principal', ['Pedidos', 'Historial'], key='navigation', on_change=clear_order)
alert_settings()
preserve_order_filters(page)
render(Path({str(restaurant.path)!r}), page, monotonic() + 3600)
''').run()
    if pending:
        app.radio(key='Pedidos-scope').set_value('Solicitudes pendientes').run()
    return app


def button(app, label):
    found, = [element for element in app.button if element.label == label]
    return found


def open_order(app, order_id):
    app.button(key=f'open-{order_id}').click().run()
    assert not app.exception and not app.error


def submit_cancel(app, label, *, reason=REASON, confirm=True, cost=0, refund=0):
    if label != 'Rechazar solicitud':
        app.text_area[0].set_value(reason)
        amounts = {field.label: field for field in app.number_input}
        amounts['Costo efectivamente incurrido (COP)'].set_value(cost)
        amounts['Reembolso ya realizado (COP)'].set_value(refund)
    next(field for field in app.checkbox if field.label == 'Confirmo la operación').set_value(confirm)
    button(app, label).click().run()
    assert not app.exception


def outbox(restaurant):
    # Observe durable delivery intents without running a bot or sending anything.
    with transaction(restaurant.path, write=False) as db:
        return [tuple(row) for row in db.execute('SELECT * FROM telegram_outbox ORDER BY id')]


def assert_event(restaurant, before, order_id, event, message):
    after = outbox(restaurant)
    assert len(after) == len(before) + 1 and after[:-1] == before
    with transaction(restaurant.path, write=False) as db:
        newest = db.execute('''SELECT event_key, event, order_id, chat_id, message FROM telegram_outbox
                              ORDER BY id DESC LIMIT 1''').fetchone()
    assert tuple(newest) == (f'order:{order_id}:{event}', event, order_id, OWNER,
                             f'Pedido #{order_id} · {message}')


def assert_transition(restaurant, order_id, before, old, new):
    reopened = Restaurant(restaurant.path)
    assert reopened.get_order(order_id)['status'] == new
    history = reopened.history(order_id)
    assert history[:-1] == before
    assert (history[-1]['old_status'], history[-1]['new_status'], history[-1]['actor']) == (
        old, new, 'administrador')


def snapshot(restaurant, order_id):
    return (restaurant.path.read_bytes(), restaurant.get_order(order_id),
            restaurant.history(order_id), outbox(restaurant))


def submit_transition(restaurant, old, new, action, message):
    order_id = create_order(restaurant, status=old)
    history, events = restaurant.history(order_id), outbox(restaurant)
    app = dashboard(restaurant)
    assert app.button(key=f'open-{order_id}').label == f'{action} · #{order_id}'
    open_order(app, order_id)
    app.checkbox(key=f'confirm-next-{order_id}-{old}').check()
    button(app, action).click().run()
    assert not app.exception and not app.error
    assert [item.value for item in app.success] == ['Estado actualizado.']
    assert_transition(restaurant, order_id, history, old, new)
    assert_event(restaurant, events, order_id, new, message)
    return app, order_id


def test_waiting_order_starts_preparation(restaurant):
    app, order_id = submit_transition(restaurant, 'EN_ESPERA', 'EN_PROCESO', 'Iniciar preparación',
                                      '👨‍🍳 ¡Aceptamos tu pedido! Ya lo estamos preparando.')
    assert app.subheader[0].value == f'Pedido #{order_id} · En preparación'
    button(app, 'Volver al listado').click().run()
    assert app.button(key=f'open-{order_id}').label == f'Marcar en camino · #{order_id}'


def test_preparing_order_moves_to_sent_lane(restaurant):
    app, order_id = submit_transition(restaurant, 'EN_PROCESO', 'ENVIADO', 'Marcar en camino',
                                      '🛵 ¡Tu pedido está en camino!')
    button(app, 'Volver al listado').click().run()
    waiting, preparing, sent = app.columns[-3:]
    assert not waiting.button and not preparing.button
    assert [element.label for element in sent.button] == [f'Marcar como entregado · #{order_id}']


def test_sent_order_completion_moves_to_history(restaurant):
    app, order_id = submit_transition(restaurant, 'ENVIADO', 'COMPLETADO', 'Marcar como entregado',
                                      '✅ Pedido entregado. ¡Gracias por elegir PolloSmart!')
    assert f'open-{order_id}' not in [element.key for element in app.button]
    app.radio(key='navigation').set_value('Historial').run()
    assert not app.exception and not app.error
    assert app.button(key=f'open-{order_id}').label == f'Ver detalle · #{order_id}'
    open_order(app, order_id)
    assert app.subheader[0].value == f'Pedido #{order_id} · Entregado'


def test_pending_cancellation_approval(restaurant):
    order_id = create_order(restaurant, status='EN_PROCESO', pending=True)
    before = snapshot(restaurant, order_id)
    app = dashboard(restaurant, pending=True)
    open_order(app, order_id)
    app.radio(key=f'cancel-action-{order_id}').set_value('Aprobar solicitud').run()
    submit_cancel(app, 'Aprobar solicitud', cost=500)
    assert not app.error
    assert [item.value for item in app.success] == ['Operación registrada.']
    assert f'open-{order_id}' not in [element.key for element in app.button]
    detail = restaurant.get_order(order_id)
    cancellation, request = detail['cancellation'], detail['cancellation_request']
    assert (cancellation['reason'], cancellation['actor'], cancellation['incurred_cost'],
            cancellation['order_value'], cancellation['refunded']) == (REASON, 'administrador', 500, detail['total'], 0)
    assert (request['status'], request['reason'], request['resolved_by']) == ('APROBADA', REQUEST, 'administrador')
    assert request['resolved_at'] and not CustomerOrders(restaurant, 0).status(OWNER, order_id)['cancellation_pending']
    assert detail['payments'] == before[1]['payments'] and detail['payment_status'] == before[1]['payment_status']
    assert_transition(restaurant, order_id, before[2], 'EN_PROCESO', 'CANCELADO')
    assert_event(restaurant, before[3], order_id, 'APROBADA',
                 '❌ Aprobamos tu solicitud: cancelamos tu pedido.')


def reject_pending(restaurant, status):
    order_id = create_order(restaurant, status=status, pending=True)
    before = restaurant.get_order(order_id)
    history, events = restaurant.history(order_id), outbox(restaurant)
    app = dashboard(restaurant, pending=True)
    open_order(app, order_id)
    assert app.radio(key=f'cancel-action-{order_id}').options == ['Rechazar solicitud']
    assert not app.text_area
    unchanged = snapshot(restaurant, order_id)
    for operation in (lambda: restaurant.resolve_cancellation_request(order_id, approve=True),
                      lambda: restaurant.cancel_order(order_id, REASON, 'administrador')):
        with pytest.raises(ValueError) as exc:
            operation()
        assert str(exc.value) == 'Cancellation not authorized; sent orders require separate handling'
        assert snapshot(restaurant, order_id) == unchanged
    assert [item.value for item in app.info] == [
        'No se puede cancelar un pedido en camino o entregado desde este panel. Es posible rechazar su solicitud.']
    submit_cancel(app, 'Rechazar solicitud')
    assert not app.error
    assert [item.value for item in app.success] == ['Operación registrada.']
    assert f'Solicitud rechazada: {REQUEST}' in [item.value for item in app.text]
    after = restaurant.get_order(order_id)
    request = after.pop('cancellation_request')
    before.pop('cancellation_request')
    assert after == before and after['status'] == status and after['cancellation'] is None
    assert (request['status'], request['resolved_by']) == ('RECHAZADA', 'administrador')
    assert request['resolved_at'] and restaurant.list_orders(cancellation_pending=True) == []
    assert restaurant.history(order_id) == history
    assert_event(restaurant, events, order_id, 'RECHAZADA', 'No pudimos aprobar tu solicitud de cancelación. Tu pedido sigue en curso.')
    button(app, 'Volver al listado').click().run()
    assert f'open-{order_id}' not in [element.key for element in app.button]


def test_completed_order_request_can_be_rejected(restaurant):
    reject_pending(restaurant, 'COMPLETADO')


def test_sent_order_request_is_reject_only(restaurant):
    reject_pending(restaurant, 'ENVIADO')


def test_excessive_approval_refund_is_inline_and_atomic(restaurant):
    order_id = create_order(restaurant, status='EN_PROCESO', pending=True)
    restaurant.register_payment(order_id, 'efectivo', 2000)
    app = dashboard(restaurant, pending=True)
    open_order(app, order_id)
    app.radio(key=f'cancel-action-{order_id}').set_value('Aprobar solicitud').run()
    before = snapshot(restaurant, order_id)
    submit_cancel(app, 'Aprobar solicitud', refund=2100)
    assert [item.value for item in app.error] == [REFUND_ERROR]
    assert not app.success and app.subheader[0].value == f'Pedido #{order_id} · En preparación'
    assert CustomerOrders(restaurant, 0).status(OWNER, order_id)['cancellation_pending']
    assert snapshot(restaurant, order_id) == before


def test_cancellation_boundary_matrix(restaurant, subtests):
    integer_error = 'Expected an integer between 0 and the SQLite integer limit'
    for case, received, cost, refund, error in (
        ('blank reason', 0, 0, 0, CONFIRM_ERROR),
        ('missing confirmation', 0, 0, 0, CONFIRM_ERROR),
        ('negative cost', 0, -1, 0, integer_error),
        ('negative refund', 0, 0, -1, integer_error),
        ('refund without receipts', 0, 0, 100, REFUND_ERROR),
        ('refund above partial receipts', 100, 0, 200, REFUND_ERROR),
        ('refund equal to receipts', 100, 0, 100, None),
    ):
        with subtests.test(case=case):
            order_id = create_order(restaurant)
            if received:
                restaurant.register_payment(order_id, 'efectivo', received)
            if case == 'refund without receipts':
                restaurant.register_payment(order_id, 'transferencia', 100, status='PENDIENTE')
            before = snapshot(restaurant, order_id)
            if cost < 0 or refund < 0:
                with pytest.raises(ValueError) as exc:
                    restaurant.cancel_order(order_id, REASON, 'administrador', incurred_cost=cost, refunded=refund)
                assert str(exc.value) == error
            else:
                app = dashboard(restaurant)
                open_order(app, order_id)
                submit_cancel(app, 'Cancelar pedido', reason='   ' if case == 'blank reason' else REASON,
                              confirm=case != 'missing confirmation', refund=refund)
                assert [item.value for item in app.error] == ([error] if error else [])
                assert [item.value for item in app.success] == ([] if error else ['Operación registrada.'])
            if error:
                assert snapshot(restaurant, order_id) == before
            else:
                detail = restaurant.get_order(order_id)
                cancellation = detail.pop('cancellation')
                assert (cancellation['reason'], cancellation['actor'], cancellation['order_value'],
                        cancellation['incurred_cost'], cancellation['refunded']) == (
                    REASON, 'administrador', before[1]['total'], 0, received)
                expected = {**before[1], 'status': 'CANCELADO', 'payment_status': 'REEMBOLSADO'}
                expected.pop('cancellation')
                assert detail == expected
                assert_transition(restaurant, order_id, before[2], 'EN_ESPERA', 'CANCELADO')
                assert_event(restaurant, before[3], order_id, 'CANCELADO', '❌ Cancelamos tu pedido.')
                assert f'open-{order_id}' not in [element.key for element in app.button]
