"""Bogotá-period financial widgets and restricted reports."""
from datetime import datetime, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from app.services.analytics import Analytics
from app.services.catalog import Catalog
from dashboard.order_queries import BOGOTA
from dashboard.views.orders import STATES, cop, state_label

COMPLETION_FALLBACK_CAPTION = 'Sin historial de finalización se usa la fecha de creación del pedido.'


def dates(today):
    choice = st.selectbox('Período', ('Hoy', 'Ayer', 'Últimos siete días', 'Mes actual', 'Año actual', 'Rango personalizado'))
    if choice == 'Hoy':
        return today, today
    if choice == 'Ayer':
        yesterday = today - timedelta(days=1)
        return yesterday, yesterday
    if choice == 'Últimos siete días':
        return today - timedelta(days=6), today
    if choice == 'Mes actual':
        return today.replace(day=1), today
    if choice == 'Año actual':
        return today.replace(month=1, day=1), today
    a, b = st.columns(2)
    return a.date_input('Desde', today - timedelta(days=6)), b.date_input('Hasta', today)


def metric_row(entries):
    for column, (label, value) in zip(st.columns(len(entries)), entries):
        column.metric(label, value, border=True)


def report_charts(daily, states, products):
    left, right = st.columns([3, 2])
    with left:
        st.subheader('Ventas completadas por fecha')
        if daily:
            frame = pd.DataFrame(daily, columns=['Fecha', 'Ventas (COP)'])
            chart = px.bar(frame, x='Fecha', y='Ventas (COP)', color_discrete_sequence=['#AD3B0B'])
            st.plotly_chart(chart, config={'displayModeBar': False, 'locale': 'es'})
        else:
            st.info('No hay ventas completadas para graficar.')
    with right:
        st.subheader('Distribución de pedidos')
        active = [(state_label(status), count, STATES[status][2]) for status, count in states.items() if count]
        if active:
            frame = pd.DataFrame(active, columns=['Estado', 'Pedidos', 'Color'])
            chart = px.pie(frame, names='Estado', values='Pedidos', hole=.6, color='Estado',
                           color_discrete_map=dict(zip(frame['Estado'], frame['Color'])))
            st.plotly_chart(chart, config={'displayModeBar': False, 'locale': 'es'})
        else:
            st.info('No hay pedidos para el período.')
    st.subheader('Productos más vendidos')
    if products:
        frame = pd.DataFrame(products[:10], columns=['Producto', 'Unidades'])
        chart = px.bar(frame, x='Unidades', y='Producto', orientation='h', color_discrete_sequence=['#AD3B0B'])
        chart.update_yaxes(autorange='reversed')
        st.plotly_chart(chart, config={'displayModeBar': False, 'locale': 'es'})
    else:
        st.info('No hay productos vendidos para el período.')


def expense_form(path, today):
    st.subheader('Registrar gasto operativo')
    if notice := st.session_state.pop('expense_notice', None):
        st.success(notice)
    with st.form('expense', clear_on_submit=True):
        a, b = st.columns(2)
        day = a.date_input('Fecha del gasto', today)
        amount = b.number_input('Valor (COP)', min_value=1, step=100)
        category = st.text_input('Categoría', max_chars=100)
        description = st.text_input('Descripción', max_chars=500)
        if st.form_submit_button('Guardar gasto', type='primary'):
            try:
                Analytics(path).register_expense(day, category, description, amount)
            except ValueError:
                st.error('Ingresá una fecha, una categoría, una descripción y un valor positivo.')
            else:
                st.session_state.expense_notice = 'Gasto registrado.'
                st.rerun()


def discard_history_export():
    st.session_state.pop('order_csv', None)


def history_export(path):
    # Historial returns before rendering the export controls for reversed dates.
    start = st.session_state.get('Historial-start')
    end = st.session_state.get('Historial-end')
    if start is not None and end is not None and start > end:
        discard_history_export()

    def render(start, end, statuses, search):
        st.caption('CSV sin nombres, teléfonos, direcciones, observaciones ni otros textos del cliente. Se aplican las fechas y los estados; la búsqueda por cliente solo afecta la vista privada.')
        filters = (start, end, tuple(statuses), search)
        stored = st.session_state.get('order_csv')
        if stored and stored[0] != filters:
            discard_history_export()
            stored = None
        if st.button('Preparar CSV sin datos personales', disabled=not statuses):
            stored = (filters, Analytics(path).orders_csv(start, end, statuses=statuses))
            st.session_state.order_csv = stored
        if stored:
            st.download_button('Descargar CSV', stored[1], file_name='pollosmart-pedidos.csv', mime='text/csv')
    return render


def reports(path, *, finance):
    today = datetime.now(BOGOTA).date()
    start, end = dates(today)
    if start > end:
        st.warning('La fecha inicial debe ser anterior o igual a la final.')
        return
    service = Analytics(path)
    report = service.report(start, end)
    totals = report['totals']
    states = {key: report['by_state'].get(key, 0) for key in STATES if key != 'BORRADOR'}
    sales = totals['completed_sales']
    completed = totals['completed_orders']
    cost = totals['product_cost']
    expenses = totals['operating_expenses']
    losses = totals['cancellation_costs']
    incomplete = report['completeness']['incomplete_order_items']
    gross = sales - cost if completed and not incomplete else None
    net = sales - cost - expenses - losses if not incomplete and (completed or expenses or losses) else None
    margin = f'{net / sales:.1%}' if net is not None and sales else '—'
    st.caption(f'{start:%d/%m/%Y} al {end:%d/%m/%Y} · Bogotá · COP')
    if report['completeness']['completion_date_fallbacks']:
        st.caption(COMPLETION_FALLBACK_CAPTION)
    if not (sum(states.values()) or report['by_date']):
        st.info('Todavía no hay datos para este período.')
    metric_row([('Pedidos creados hoy', sum(v for k, v in service.report(today, today)['by_state'].items() if k != 'BORRADOR')),
                ('Ventas completadas', cop(sales)), ('Costos directos', cop(cost) if not incomplete else 'Incompletos'),
                ('Gastos registrados', cop(expenses))])
    metric_row([('Utilidad bruta', cop(gross)), ('Utilidad neta estimada', cop(net)),
                ('Margen neto estimado', margin), ('Pagos recibidos', cop(totals['payments_received']))])
    metric_row([('Pollos equivalentes', '—' if incomplete else f"{totals['chicken_quarters'] / 4:g}"),
                ('Valor promedio por venta', cop(sales / completed) if completed else '—'),
                ('Ventas completadas (pedidos)', completed)])
    metric_row([(state_label(key), value) for key, value in states.items()])
    if incomplete:
        st.warning(f'Hay {incomplete} pedidos completados con líneas ausentes o inconsistentes. La utilidad no puede calcularse por completo.')
    st.caption('Las utilidades dependen de los costos y gastos registrados. Un valor cero no demuestra que no existan gastos.')
    daily = [(day, m['completed_sales']) for day, m in report['by_date'].items() if m['completed_orders']]
    names = {r['id']: r['name'] for r in Catalog(path).list_products()}
    products = [(names.get(key, f'Producto {key}'), m['quantity'])
                for key, m in sorted(report['by_product'].items(), key=lambda entry: (-entry[1]['quantity'], entry[0]))]
    report_charts(daily, states, products)
    if finance:
        st.subheader('Cancelaciones y reembolsos')
        count = sum(states.values())
        metric_row([('Tasa de cancelación de la cohorte', f"{states['CANCELADO'] / count:.1%}" if count else '—'),
                    ('Valor de pedidos cancelados', cop(report['cancelled_value'])),
                    ('Pérdida: costos incurridos', cop(losses)), ('Reembolsos registrados', cop(totals['refunds']))])
        st.subheader('Horas de mayor demanda')
        hourly = report['demand_by_hour']
        if hourly:
            frame = pd.DataFrame([(f'{hour:02d}:00', count) for hour, count in hourly.items()],
                                 columns=['Hora (Bogotá)', 'Pedidos confirmados'])
            st.plotly_chart(px.bar(frame, x='Hora (Bogotá)', y='Pedidos confirmados', color_discrete_sequence=['#AD3B0B']))
        else:
            st.info('No hay pedidos para estimar la demanda por hora.')
        st.subheader('Ingresos por fecha')
        grouping = st.radio('Agrupar por', ['Día', 'Mes', 'Año'], horizontal=True)
        periods = {}
        chars = {'Día': 10, 'Mes': 7, 'Año': 4}[grouping]
        for day, metrics in report['by_date'].items():
            if not (metrics['completed_orders'] or metrics['payments_received']):
                continue
            values = periods.setdefault(day[:chars], [0, 0])
            values[0] += metrics['completed_sales']
            values[1] += metrics['payments_received']
        if periods:
            st.dataframe(pd.DataFrame([(day, cop(v[0]), cop(v[1])) for day, v in periods.items()],
                                      columns=['Período', 'Ventas completadas', 'Pagos recibidos']), hide_index=True)
        else:
            st.caption('No hay ventas ni pagos registrados para el período.')
        with st.expander('Cómo se calculan las cifras'):
            for line in report['completeness']['guidance']:
                st.caption(line)
            st.caption('Utilidad bruta = ventas − costo directo. Neta estimada = bruta − gastos − costos de cancelación. Margen = neta ÷ ventas.')
        expense_form(path, today)
