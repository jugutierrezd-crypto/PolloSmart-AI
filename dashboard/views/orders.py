"""Operations board, cancellation workflow, and private order history."""
from datetime import UTC, datetime
from time import monotonic

import pandas as pd
import streamlit as st

from app.services.restaurant import NEXT_STATUS, Restaurant
from dashboard.order_queries import BOGOTA, earliest_order_date, order_page, payment_methods

STATES = {
    'EN_ESPERA': ('🟠', 'En espera', '#AD3B0B'),
    'EN_PROCESO': ('🔵', 'En preparación', '#2453A6'),
    'ENVIADO': ('🟣', 'Enviado', '#7041A6'),
    'COMPLETADO': ('🟢', 'Completado', '#247047'),
    'CANCELADO': ('🔴', 'Cancelado', '#A22E3B'),
    'BORRADOR': ('⚪', 'Borrador', '#5A5552'),
}


def cop(value):
    return '—' if value is None else '$\u00a0' + f'{value:,.0f}'.replace(',', '.')


def local_time(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC).astimezone(BOGOTA)


def state_label(value):
    return STATES[value][1]


def readable(value):
    return value.replace('_', ' ').capitalize() if value else 'Sin registrar'


def card(row, *, board=False):
    icon, name, _ = STATES[row['status']]
    with st.container(border=True):
        st.markdown(f'**{icon} #{row["id"]} · {name}**')
        st.text(row['display_name'])
        st.caption(local_time(row['created_at']).strftime('%d/%m/%Y · %H:%M'))
        if board and row['confirmed_at']:
            minutes = max(0, int((datetime.now(BOGOTA) - local_time(row['confirmed_at'])).total_seconds()) // 60)
            st.caption(f'Desde la confirmación: {minutes // 60} h {minutes % 60} min')
        if row['items']:
            st.text('\n'.join(f"{item['quantity']} × {item['product_name']}" for item in row['items']))
        st.text(f"{readable(row['payment_method'])} · {readable(row['payment_status'])}\nTotal: {cop(row['total'])}")
        if board:
            st.text(f"Dirección: {row['address']}\nTeléfono: {row['display_phone'] or '—'}\nObservaciones: {row['notes'] or '—'}")
        if row['request_status']:
            st.caption('Solicitud: ' + readable(row['request_status']))
            st.text(row['request_reason'])
        if row['cancellation_reason']:
            st.text(f"Motivo: {row['cancellation_reason']}\nResponsable: {row['cancellation_actor']}\n"
                    f"Valor del pedido: {cop(row['cancelled_value'])}\nCosto incurrido: {cop(row['incurred_cost'])}\n"
                    f"Reembolso registrado: {cop(row['refunded'])}")
        if st.button('Abrir gestión' if board else 'Ver detalle', key=f"open-{row['id']}"):
            st.session_state.selected_order = row['id']
            st.rerun()


def _close_detail():
    st.session_state.pop('selected_order', None)


def _detail(path, page, order_id):
    restaurant = Restaurant(path)
    order = restaurant.get_order(order_id)
    status = order['status']
    st.subheader(f'Pedido #{order_id} · {state_label(status)}')
    st.button('Volver al listado', on_click=_close_detail)
    notice = st.session_state.pop('order_notice', None)
    if notice:
        st.success(notice)
    st.text(f"Total: {cop(order['total'])}\nMétodo: {readable(order['payment_method'])}\n"
            f"Estado del pago: {readable(order['payment_status'])}")
    if order['items']:
        st.table(pd.DataFrame([{'Producto (ID)': i['product_id'], 'Cantidad': i['quantity'],
                               'Precio unitario': cop(i['unit_price'])} for i in order['items']]))
    with st.expander('Cambios de estado y pagos'):
        for entry in restaurant.history(order_id):
            st.text(f"{local_time(entry['changed_at']):%d/%m/%Y %H:%M} · "
                    f"{readable(entry['old_status'])} → {readable(entry['new_status'])} · {entry['actor']}")
        for payment in order['payments']:
            st.text(f"{local_time(payment['created_at']):%d/%m/%Y %H:%M} · {payment['method']} · "
                    f"{readable(payment['status'])} · {cop(payment['amount'])}")
        if not order['payments']:
            st.caption('Sin pagos registrados.')
    request = order['cancellation_request']
    if request:
        st.text(f"Solicitud {readable(request['status']).lower()}: {request['reason']}")
    if cancellation := order['cancellation']:
        st.text(f"Cancelación: {cancellation['reason']} · {cancellation['actor']}\n"
                f"Valor: {cop(cancellation['order_value'])} · Costo incurrido: {cop(cancellation['incurred_cost'])} · "
                f"Reembolso registrado: {cop(cancellation['refunded'])}")
    if page == 'Historial':
        return
    next_status = NEXT_STATUS.get(status)
    if page == 'Pedidos' and next_status and st.button('Pasar a: ' + state_label(next_status), type='primary'):
        try:
            restaurant.update_status(order_id, next_status, actor='administrador')
        except ValueError:
            st.error('No se pudo avanzar. Actualizá y verificá el estado del pedido.')
        else:
            st.session_state.order_notice = 'Estado actualizado.'
            st.rerun()
    _cancellation_form(restaurant, order, request)


def _cancellation_form(restaurant, order, request):
    pending = request is not None and request['status'] == 'PENDIENTE'
    allowed = order['status'] in ('EN_ESPERA', 'EN_PROCESO')
    if not allowed and not pending:
        return
    if not allowed:
        st.info('No se puede cancelar un pedido enviado o completado desde este panel. Es posible rechazar su solicitud.')
    order_id = order['id']
    st.subheader('Gestionar cancelación')
    if pending:
        choices = ['Rechazar solicitud', 'Aprobar solicitud'] if allowed else ['Rechazar solicitud']
        action = st.radio('Operación', choices, horizontal=True, key=f'cancel-action-{order_id}')
    else:
        action = 'Cancelar pedido'
    reject = action == 'Rechazar solicitud'
    with st.form(f'cancel-{order_id}-{action}'):
        if not reject:
            reason = st.text_area('Motivo de la cancelación', max_chars=500)
            cost = st.number_input('Costo efectivamente incurrido (COP)', min_value=0, step=100)
            refund = st.number_input('Reembolso ya realizado (COP)', min_value=0, step=100)
            st.caption('Esta operación solo registra importes, no mueve dinero.')
        confirmed = st.checkbox('Confirmo la operación')
        if not st.form_submit_button(action, type='primary'):
            return
        if not confirmed or (not reject and not reason.strip()):
            st.error('Confirmá la operación e ingresá el motivo si vas a cancelar.')
            return
        try:
            if reject:
                restaurant.resolve_cancellation_request(order_id, approve=False)
            elif pending:
                restaurant.resolve_cancellation_request(order_id, approve=True, incurred_cost=cost,
                                                        refunded=refund, reason=reason)
            else:
                restaurant.cancel_order(order_id, reason, 'administrador', incurred_cost=cost, refunded=refund)
        except ValueError:
            st.error('No se pudo guardar. Revisá el estado actual y que el reembolso no exceda lo recibido.')
        else:
            st.session_state.order_notice = 'Operación registrada.'
            st.rerun()


def orders(path, page, export=None, *, expiry):
    if order_id := st.session_state.get('selected_order'):
        _detail(path, page, order_id)
        return
    today = datetime.now(BOGOTA).date()
    start_default = earliest_order_date(path, today)
    start, end = st.columns(2)
    start = start.date_input('Fecha inicial', start_default, key=f'{page}-start')
    end = end.date_input('Fecha final', today, key=f'{page}-end')
    if start > end:
        st.warning('La fecha inicial debe ser anterior o igual a la final.')
        return
    search = st.text_input('Buscar por número o nombre del cliente', max_chars=100, key=f'{page}-search')
    potential = tuple(STATES) if page == 'Historial' else tuple(STATES)[:-1]
    if page == 'Cancelaciones':
        scope = st.radio('Vista', ['Solicitudes pendientes', 'Pedidos cancelados'], horizontal=True)
        pending = scope == 'Solicitudes pendientes'
        statuses = potential if pending else ('CANCELADO',)
    else:
        pending = False
        statuses = st.multiselect('Estados', potential, default=potential, format_func=state_label, key=f'{page}-states')
    method = None
    if page == 'Pedidos':
        method = st.selectbox('Método de pago', [None, *payment_methods(path)], format_func=lambda m: m or 'Todos')
    if export and page == 'Historial':
        export(start, end, statuses, search)

    @st.fragment(run_every='20s' if page == 'Pedidos' else None)
    def listing():
        if monotonic() >= expiry:
            st.rerun()
        if page == 'Pedidos':
            st.caption('Actualización cada 20 segundos. La gestión del pedido se abre aparte y no se interrumpe.')
            layout = st.radio('Disposición', ['Tablero', 'Lista compacta'], horizontal=True)
        else:
            layout = 'Lista compacta'
        number = int(st.number_input('Página', min_value=1, step=1, key=f'{page}-position'))
        groups = [(status,) for status in statuses] if layout == 'Tablero' else [statuses]
        if not groups or not statuses:
            st.info('Seleccioná al menos un estado.')
            return
        columns = st.columns(len(groups)) if len(groups) > 1 else [st.container()]
        for group, column in zip(groups, columns):
            with column:
                if layout == 'Tablero':
                    st.markdown(f'**{STATES[group[0]][0]} {state_label(group[0])}**')
                rows, more = order_page(path, start, end, statuses=group, search=search, method=method,
                                        offset=(number - 1) * 12, size=12, pending_only=pending)
                for row in rows:
                    card(row, board=page == 'Pedidos')
                if not rows:
                    st.caption('No hay pedidos en esta página.')
                if more:
                    st.caption('Hay más pedidos en la página siguiente.')

    listing()
