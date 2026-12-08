"""Operations board, cancellation workflow, and private order history."""
from contextlib import nullcontext
from datetime import UTC, datetime

import pandas as pd
import streamlit as st

from app.order_states import STATE_NAMES, state_name
from app.services.restaurant import NEXT_STATUS, Restaurant
from dashboard.order_queries import (ACTIVE_STATES, BOGOTA, attention_orders, earliest_order_date,
                                     order_contact, order_page, order_receipts, payment_methods)
from dashboard.ui import automatic_refresh_available, preserve_widgets, refresh_region, waiting_threshold

STATES = {
    'EN_ESPERA': ('○', STATE_NAMES['EN_ESPERA'], '#AD3B0B'),
    'EN_PROCESO': ('◐', STATE_NAMES['EN_PROCESO'], '#2453A6'),
    'ENVIADO': ('→', STATE_NAMES['ENVIADO'], '#7041A6'),
    'COMPLETADO': ('🟢', STATE_NAMES['COMPLETADO'], '#247047'),
    'CANCELADO': ('🔴', STATE_NAMES['CANCELADO'], '#A22E3B'),
    'BORRADOR': ('⚪', STATE_NAMES['BORRADOR'], '#5A5552'),
}

NEXT_ACTIONS = {'EN_ESPERA': 'Iniciar preparación', 'EN_PROCESO': 'Marcar en camino',
                'ENVIADO': 'Marcar como entregado'}
HISTORY_DEFAULT = ('COMPLETADO', 'CANCELADO')
HISTORY_STATES = (*HISTORY_DEFAULT, 'BORRADOR', *ACTIVE_STATES)
PENDING_VIEW = 'Solicitudes pendientes'
ATTENTION_VIEW = 'Requieren atención'
ATTENTION_PAGE_SIZE = 12
FILTERS = ('start', 'end', 'search', 'states', 'method', 'unpaid', 'position', 'layout', 'explicit-dates')
PAUSED_LISTING = 'paused-order-listing'


def reset_order_filters(view):
    if view == 'Historial':
        _close_detail()
    for suffix in FILTERS:
        st.session_state.pop(f'{view}-{suffix}', None)


def attention_reason(order):
    return 'Solicitud de cancelación pendiente' if order['pending'] else 'Umbral de espera alcanzado'


def request_attention_navigation(order_id=None):
    # Apply navigation outside the fragment, before the sidebar widget is created.
    st.session_state.attention_target = order_id
    st.rerun()


def route_attention_target():
    if 'attention_target' not in st.session_state:
        return
    order_id = st.session_state.pop('attention_target')
    view = ATTENTION_VIEW if order_id is None else 'Pedidos'
    reset_order_filters(view)
    _close_detail()
    st.session_state.pop('order_notice', None)
    st.session_state.navigation = 'Pedidos'
    st.session_state['Pedidos-scope'] = view
    if order_id is not None:
        st.session_state['Pedidos-search'] = f'#{order_id}'


def preserve_order_filters(page):
    view = st.session_state.get('Pedidos-scope', 'Pedidos') if page == 'Pedidos' else page
    standalone_detail = page == 'Pedidos' and st.session_state.get('selected_order')
    if page != 'Pedidos' or standalone_detail:
        preserve_widgets('Pedidos-scope')
    for scope in ('Pedidos', PENDING_VIEW, ATTENTION_VIEW, 'Historial'):
        if scope != view or standalone_detail:
            preserve_widgets(*(f'{scope}-{suffix}' for suffix in FILTERS))


def cop(value):
    return '—' if value is None else '$\u00a0' + f'{value:,.0f}'.replace(',', '.')


def local_time(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC).astimezone(BOGOTA)


def state_label(value):
    return STATES[value][1]


def history_state(value):
    return state_name(value) if value else 'Sin registrar'


def readable(value):
    return value.replace('_', ' ').capitalize() if value else 'Sin registrar'


PAYMENT_RECEIVED = {'PENDIENTE': '⏳ Pago pendiente', 'PARCIAL': '◐ Pago recibido en parte',
                    'PAGADO': '✅ Pago recibido', 'REEMBOLSO_PARCIAL': '↩️ Reembolso parcial',
                    'REEMBOLSADO': '↩️ Reembolsado'}


def payment_line(order):
    """Chosen method (customer preference) is not money received; say both in words, not only color."""
    method = f"💳 Eligió: {order['payment_method'].lower()}" if order.get('payment_method') else '💳 Sin método elegido'
    return f"{method} · {PAYMENT_RECEIVED.get(order.get('payment_status'), readable(order.get('payment_status')))}"


def _cancellation_amounts(value, incurred_cost, refunded):
    return f'Valor: {cop(value)} · Costo incurrido: {cop(incurred_cost)} · Reembolso registrado: {cop(refunded)}'


def card(row, *, now, active_board=False, history=False):
    status = row['status']
    icon, name, _ = STATES[status]
    order_id = row['id']
    with st.container(border=True):
        st.markdown(f'**{icon} #{order_id} · {name}**')
        if row['items']:
            st.text('\n'.join(f"{item['quantity']} × {item['product_name']}" for item in row['items']))
        if status != 'BORRADOR':
            st.caption(payment_line(row) + (' · 📎 Comprobante recibido' if row.get('receipts') else ''))
        if active_board:
            if row['confirmed_at']:
                minutes = max(0, int((now - local_time(row['confirmed_at'])).total_seconds()) // 60)
                st.caption(f'Desde la confirmación: {minutes // 60} h {minutes % 60} min')
                if status == 'EN_ESPERA' and minutes >= waiting_threshold():
                    st.warning('Umbral de espera alcanzado')
            else:
                st.caption('Sin hora de confirmación registrada.')
        else:
            st.caption(local_time(row['created_at']).strftime('%d/%m/%Y · %H:%M'))
        if history and status == 'CANCELADO' and row['cancellation_actor'] is not None:
            amounts = _cancellation_amounts(row['cancelled_value'], row['incurred_cost'], row['refunded'])
            st.text(f"Cancelación: {row['cancellation_actor']} · Motivo disponible en el detalle\n{amounts}")
        if row['request_status'] == 'PENDIENTE':
            st.caption('Solicitud de cancelación pendiente')
        action = NEXT_ACTIONS[status] if active_board else 'Ver detalle'
        label = f'{action} · #{order_id}'
        if history:
            st.button(label, key=f'open-{order_id}', on_click=_open_detail, args=(order_id,))
        elif st.button(label, key=f'open-{order_id}', type='primary' if active_board else 'secondary'):
            _open_detail(order_id)
            st.rerun()


def _open_detail(order_id):
    st.session_state.selected_order = order_id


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
    name, phone = order_contact(path, order_id)
    st.text(f"Cliente: {name}\nDirección: {order['address']}\nTeléfono: {phone or '—'}\n"
            f"Observaciones: {order['notes'] or '—'}")
    st.text(f"Total: {cop(order['total'])}\n{payment_line(order)}\n"
            'El método es lo que eligió el cliente; el pago cuenta como recibido solo cuando se registra.')
    receipts = order_receipts(path, order_id)
    for receipt in receipts:
        where = ('reenviado al chat del restaurante' if receipt['forwarded_at']
                 else 'sin reenviar: configurá POLLOSMART_RECEIPTS_CHAT_ID en el bot para verlo')
        st.text(f"📎 Comprobante ({receipt['kind']}) · {local_time(receipt['received_at']):%d/%m/%Y %H:%M} · {where}")
    if receipts:
        st.caption('Revisá el comprobante en Telegram y, si el dinero llegó, registralo abajo como pago recibido.')
    if order['items']:
        st.table(pd.DataFrame([{'Producto (ID)': i['product_id'], 'Cantidad': i['quantity'],
                               'Precio unitario': cop(i['unit_price'])} for i in order['items']]))
    with st.expander('Cambios de estado y pagos'):
        for entry in restaurant.history(order_id):
            st.text(f"{local_time(entry['changed_at']):%d/%m/%Y %H:%M} · "
                    f"{history_state(entry['old_status'])} → {history_state(entry['new_status'])} · {entry['actor']}")
        for payment in order['payments']:
            st.text(f"{local_time(payment['created_at']):%d/%m/%Y %H:%M} · {payment['method']} · "
                    f"{readable(payment['status'])} · {cop(payment['amount'])}")
        if not order['payments']:
            st.caption('Sin pagos registrados.')
    request = order['cancellation_request']
    if request:
        st.text(f"Solicitud {readable(request['status']).lower()}: {request['reason']}")
    if cancellation := order['cancellation']:
        amounts = _cancellation_amounts(cancellation['order_value'], cancellation['incurred_cost'],
                                        cancellation['refunded'])
        st.text(f"Cancelación: {cancellation['reason']} · {cancellation['actor']}\n{amounts}")
    _payment_form(restaurant, order)  # Also in Historial: cash is usually collected on delivery.
    if page == 'Historial':
        return
    next_status = NEXT_STATUS.get(status)
    if page == 'Pedidos' and next_status:
        _transition_form(restaurant, order_id, status, next_status)
    _cancellation_form(restaurant, order, request)


PAYMENT_METHODS = ('efectivo', 'transferencia')


def received_total(order):
    return sum(p['amount'] for p in order['payments'] if p['status'] == 'RECIBIDO')


def _payment_form(restaurant, order):
    """Record money the restaurant already received; it never charges anything."""
    if order['status'] in ('BORRADOR', 'CANCELADO'):
        return
    order_id, received = order['id'], received_total(order)
    due = order['total'] - received
    st.subheader('Pago recibido')
    st.text(f"Recibido: {cop(received)} · Saldo pendiente: {cop(due)}")
    if due <= 0:
        st.caption('El pedido ya está pagado por completo.')
        return
    chosen = order['payment_method'] if order['payment_method'] in PAYMENT_METHODS else PAYMENT_METHODS[0]
    with st.form(f'payment-{order_id}-{due}'):  # The balance in the key resets the defaults after each record.
        st.caption('Registrá solo dinero que ya recibiste. Esto no cobra ni mueve dinero.')
        method = st.selectbox('Método con el que pagó', PAYMENT_METHODS, index=PAYMENT_METHODS.index(chosen))
        amount = st.number_input('Monto recibido (COP)', min_value=1, max_value=due, value=due, step=100)
        confirmed = st.checkbox('Confirmo que el dinero ya se recibió')
        if not st.form_submit_button('Registrar pago recibido', type='primary'):
            return
        if not confirmed:
            st.error('Confirmá que el dinero ya se recibió.')
            return
        try:
            restaurant.register_payment(order_id, method, int(amount))
        except ValueError:
            st.error('No se pudo registrar. Revisá que el monto no supere el saldo y que el pedido siga vigente.')
        else:
            st.session_state.order_notice = ('Pago registrado: el pedido quedó pagado por completo.'
                                             if amount == due else f'Pago registrado. Saldo pendiente: '
                                                                   f'{cop(due - int(amount))}.')
            st.rerun()


def _transition_form(restaurant, order_id, status, next_status):
    with st.form(f'next-{order_id}-{status}'):
        st.caption(f'El pedido pasará a {state_label(next_status)}.' +
                   (' Podrás consultarlo en Historial.' if next_status == 'COMPLETADO' else ''))
        confirmed = st.checkbox('Confirmo el cambio de estado', key=f'confirm-next-{order_id}-{status}')
        if not st.form_submit_button(NEXT_ACTIONS[status], type='primary'):
            return
        if not confirmed:
            st.error('Confirmá el cambio de estado.')
            return
        try:
            restaurant.update_status(order_id, next_status, actor='administrador')
        except ValueError:
            st.error('No se pudo avanzar. Actualizá y verificá el estado del pedido.')
        else:
            st.session_state.order_notice = 'Estado actualizado.'
            if next_status == 'COMPLETADO':
                _close_detail()
            st.rerun()


def _cancellation_form(restaurant, order, request):
    pending = request is not None and request['status'] == 'PENDIENTE'
    allowed = order['status'] in ('EN_ESPERA', 'EN_PROCESO')
    if not allowed and not pending:
        return
    if not allowed:
        st.info('No se puede cancelar un pedido en camino o entregado desde este panel. Es posible rechazar su solicitud.')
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
            if not reject:
                _close_detail()
            st.rerun()


def _reset_page(view):
    st.session_state.pop(f'{view}-position', None)
    if view == 'Historial':
        _close_detail()


def _turn_history_page(delta):
    st.session_state['Historial-position'] += delta
    _close_detail()


def _select_date_range(view):
    st.session_state[f'{view}-explicit-dates'] = True
    _reset_page(view)


def _discard_paused_listing():
    st.session_state.pop(PAUSED_LISTING, None)


def _listing_card_data(row):
    # The paused snapshot needs only list-safe fields, not the private order record.
    return {key: row[key] for key in ('id', 'status', 'created_at', 'confirmed_at', 'request_status', 'items',
                                      'payment_method', 'payment_status', 'receipts')}


def _attention_listing(path, expiry):
    st.caption('Todas las fechas · Solicitudes de cancelación pendientes primero, luego pedidos en espera por antigüedad.')
    st.button('Actualizar listado')
    position = f'{ATTENTION_VIEW}-position'

    def listing():
        number = st.session_state.get(position, 1)
        offset = (number - 1) * ATTENTION_PAGE_SIZE
        now, threshold = datetime.now(BOGOTA), waiting_threshold()
        rows, total = attention_orders(path, now, threshold, size=ATTENTION_PAGE_SIZE, offset=offset)
        if offset and offset >= total:
            # Reset before rendering the widget, including on a fragment-only refresh.
            # Read page one so the newest snapshot starts with the highest priorities.
            number, offset = 1, 0
            st.session_state[position] = number
            if total:
                rows, total = attention_orders(path, now, threshold, size=ATTENTION_PAGE_SIZE)
        st.number_input('Página', min_value=1, step=1, key=position)
        st.caption(f'Página {number} · {total} en la cola de atención')
        for row in rows:
            order_id = row['id']
            if st.button(f'Ver #{order_id} · {attention_reason(row)}', key=f'open-{order_id}'):
                _open_detail(order_id)
                st.rerun()
        if not rows:
            st.caption('No hay pedidos en esta página de la cola de atención.')
        elif offset + len(rows) < total:
            st.caption('Hay más pedidos en la página siguiente.')

    refresh_region(listing, expiry=expiry, automatic=True)


def orders(path, page, export=None, *, expiry):
    view = st.session_state.get('Pedidos-scope', 'Pedidos') if page == 'Pedidos' else page
    paused = (page == 'Pedidos' and st.session_state.get('auto-refresh') is False
              and automatic_refresh_available())
    order_id = st.session_state.get('selected_order')
    if page == 'Pedidos' and (not paused or order_id):
        _discard_paused_listing()
    if order_id and page != 'Historial':
        _detail(path, view, order_id)
        return
    if notice := st.session_state.pop('order_notice', None):
        st.success(notice)
    if page == 'Pedidos':
        view = st.radio('Vista', ['Pedidos', PENDING_VIEW, ATTENTION_VIEW], key='Pedidos-scope', horizontal=True)
        if view == ATTENTION_VIEW:
            _attention_listing(path, expiry)
            return
    active_board = view == 'Pedidos'
    pending = view == PENDING_VIEW
    if active_board:
        st.caption('Desde la confirmación más antigua. Los entregados y cancelados están en Historial.')
    elif page == 'Historial':
        st.caption('Por defecto se muestran los entregados y cancelados. El filtro de estados también permite consultar y exportar borradores y pedidos activos.')
        st.caption('El listado no muestra datos de contacto. Abrí el detalle de un pedido solo cuando lo necesites.')

    today = datetime.now(BOGOTA).date()
    snapshot = st.session_state.get(PAUSED_LISTING) if paused else None
    if snapshot and snapshot['window'] == (path, today):
        # An older external order must not change the paused date filter on rerun.
        earliest = snapshot['earliest']
    else:
        earliest = earliest_order_date(path, today)
    on_filter = dict(on_change=_reset_page, args=(view,))
    on_date = dict(on_change=_select_date_range, args=(view,)) if active_board else on_filter
    follows_today = active_board and not st.session_state.get(f'{view}-explicit-dates')
    if follows_today:
        for suffix, default in (('start', earliest), ('end', today)):
            key = f'{view}-{suffix}'
            if st.session_state.get(key, default) != default:
                st.session_state.pop(key)
    start, end = st.columns(2)
    start = start.date_input('Fecha inicial', earliest, key=f'{view}-start', **on_date)
    end = end.date_input('Fecha final', today, key=f'{view}-end', **on_date)
    search = st.text_input('Buscar por número o nombre del cliente', max_chars=100,
                           key=f'{view}-search', **on_filter)
    if pending:
        statuses = (*ACTIVE_STATES, 'COMPLETADO', 'CANCELADO')
    else:
        potential = ACTIVE_STATES if active_board else HISTORY_STATES
        default = ACTIVE_STATES if active_board else HISTORY_DEFAULT
        selected = st.multiselect('Estados', potential, default=default, format_func=state_label,
                                  key=f'{view}-states', **on_filter)
        statuses = tuple(status for status in potential if status in selected)
    method = None
    layout = 'Lista compacta'
    if active_board:
        method = st.selectbox('Método de pago', [None, *payment_methods(path)], format_func=lambda m: m or 'Todos',
                              key=f'{view}-method', **on_filter)
        layout = st.radio('Disposición', ['Tablero', 'Lista compacta'], horizontal=True,
                          key=f'{view}-layout', **on_filter)
    unpaid = False if pending else st.checkbox('Solo con pago pendiente', key=f'{view}-unpaid', help=(
        'Pedidos confirmados y no cancelados que todavía no se cobraron por completo.'), **on_filter)
    st.button('Limpiar filtros', on_click=reset_order_filters, args=(view,))
    if page == 'Historial' and export is not None:
        from dashboard.views.reports import discard_history_export

        st.button('Actualizar listado', on_click=discard_history_export)
    elif paused:
        # The callback runs before date widgets read the paused snapshot.
        st.button('Actualizar listado', on_click=_discard_paused_listing)
    else:
        st.button('Actualizar listado')
    page_options = {'on_change': _close_detail} if page == 'Historial' else {}
    number = st.number_input('Página', min_value=1, step=1, key=f'{view}-position', **page_options)
    if start > end:
        st.warning('La fecha inicial debe ser anterior o igual a la final.')
        return
    if export:
        export(start, end, statuses, search)
    if not statuses:
        st.info('Seleccioná al menos un estado.')
        return

    def listing():
        now = datetime.now(BOGOTA)
        if follows_today and now.date() != today:
            # Redraw the date widgets outside this fragment. Detail forms never run here.
            st.rerun()
        groups = [(status,) for status in statuses] if layout == 'Tablero' else [statuses]
        query = (path, today, start, end, view, statuses, search, method, unpaid, number, layout)
        # Explicit query changes still fetch normally; unrelated reruns reuse the visible page.
        if snapshot and snapshot['query'] == query:
            pages = snapshot['pages']
        else:
            with st.spinner('Cargando historial…') if page == 'Historial' else nullcontext():
                pages = [order_page(path, start, end, statuses=group, search=search, method=method,
                                    offset=(number - 1) * 12, size=12, pending_only=pending,
                                    active_board=active_board, unpaid_only=unpaid) for group in groups]
            if paused:
                st.session_state[PAUSED_LISTING] = {
                    'window': (path, today), 'earliest': earliest, 'query': query,
                    'pages': [([_listing_card_data(row) for row in rows], more) for rows, more in pages],
                }
        if page == 'Historial':
            rows, more = pages[0]
            selected = order_id if any(row['id'] == order_id for row in rows) else None
            if not selected:
                _close_detail()
            if selected:
                results, inspector = st.columns([3, 2])
            else:
                results = st.container()
            with results:
                st.caption(f'Página {number} · {len(rows)} pedidos en esta página')
                for row in rows:
                    card(row, now=now, history=True)
                if not rows:
                    st.caption('No hay pedidos en esta página con los filtros seleccionados.')
                if more:
                    st.caption('Hay más pedidos en la página siguiente.')
                st.button('Anterior', disabled=number <= 1, on_click=_turn_history_page, args=(-1,))
                st.button('Siguiente', disabled=not more, on_click=_turn_history_page, args=(1,))
            if selected:
                with inspector.container(border=True):
                    st.caption('Detalle privado · Solo para consulta administrativa')
                    _detail(path, page, selected)
            return

        columns = st.columns(len(groups)) if len(groups) > 1 else [st.container()]
        for group, column, (rows, more) in zip(groups, columns, pages):
            with column:
                if layout == 'Tablero':
                    st.subheader(f'{STATES[group[0]][0]} {state_label(group[0])}')
                for row in rows:
                    card(row, now=now, active_board=active_board)
                if not rows:
                    st.caption('No hay pedidos en esta página con los filtros seleccionados.')
                if more:
                    st.caption('Hay más pedidos en la página siguiente.')

    refresh_region(listing, expiry=expiry, automatic=page == 'Pedidos')
