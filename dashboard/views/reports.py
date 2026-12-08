"""Bogotá-period financial widgets and restricted reports."""
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from app.services.analytics import Analytics
from app.services.catalog import Catalog
from dashboard.order_queries import BOGOTA
from dashboard.ui import preserve_widgets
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
        frame = pd.DataFrame(products, columns=['Producto', 'Unidades'])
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
        st.caption('El CSV incluye todas las páginas de las fechas y estados seleccionados. '
                   'La búsqueda solo afecta el listado privado. No incluye nombres, teléfonos, direcciones, '
                   'observaciones ni otros textos del cliente.')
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


_CATEGORIES = ('Ventas', 'Rentabilidad', 'Productos', 'Cancelaciones')
_CATEGORY_KEY = 'statistics-category'
_COMPARE_KEY = 'statistics-compare'
_DAYS = ('Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo')
_PERIOD = 'Período'


def profit(report):
    totals = report['totals']
    if report['completeness']['incomplete_order_items']:
        return None, None
    sales, cost = totals['completed_sales'], totals['product_cost']
    expenses, losses = totals['operating_expenses'], totals['cancellation_costs']
    gross = sales - cost if totals['completed_orders'] else None
    net = sales - cost - expenses - losses if totals['completed_orders'] or expenses or losses else None
    return gross, net


def statistics_chart(title, rows, mark, encoding):
    st.vega_lite_chart(pd.DataFrame(rows), {
        'title': title, 'mark': mark, 'encoding': encoding,
    }, theme=None)


def field(name, kind='nominal', **options):
    return {'field': name, 'type': kind, **options}


def compare_metrics(periods, rows, title, indicators, unit, *, compare, chart_title):
    axis = f'Valor ({unit})'
    points = []
    for (label, start, end, _), metrics in zip(periods, indicators):
        for name, value in metrics:
            if value is not None:
                rows.append((label, start, end, 'Totales', '', name, unit, value))
                points.append({_PERIOD: label, 'Indicador': name, axis: value})
    if points:
        st.markdown(f'**{title if compare else title.replace("Comparación de ", "Totales · ")}**')
        if compare:
            numbers, chart = st.columns(2)
        else:
            numbers = st.container()
        numbers.table(pd.DataFrame(points))
        if compare:
            with chart:
                statistics_chart(chart_title, points, {'type': 'bar', 'color': '#C2410C'}, {
                    'x': field(axis, 'quantitative'),
                    'y': field('Indicador'),
                    'yOffset': field(_PERIOD, sort=['Seleccionado', 'Anterior']),
                    'tooltip': [field(_PERIOD), field('Indicador'), field(axis, 'quantitative')],
                    'color': field(_PERIOD, scale={'domain': ['Seleccionado', 'Anterior'],
                                                  'range': ['#C2410C', '#182230']}),
                })


def period_panels(periods):
    panels = st.columns(2) if len(periods) == 2 else [st.container()]
    return zip(panels, periods, strict=True)


@contextmanager
def period_panel(panel, label, start, end):
    with panel.container(border=True):
        st.markdown(f'**Período {label.lower()} · {start:%d/%m/%Y} al {end:%d/%m/%Y}**')
        yield

def sales_view(periods, rows, *, compare):
    st.caption('Ventas completadas por fecha de entrega; pagos recibidos por fecha de registro del cobro. '
               'Un pago puede corresponder a otro período. No se suman.')
    sale, payment = 'Ventas completadas', 'Pagos recibidos'
    keys = ((sale, 'completed_sales'), (payment, 'payments_received'))
    indicators, timelines = [], []
    for label, _, _, report in periods:
        daily = [(day, name, totals[key]) for day, totals in report['by_date'].items()
                 if totals['completed_orders'] or totals['payments_received'] for name, key in keys]
        timelines.append(daily)
        indicators.append([(name, report['totals'][key]) for name, key in keys] if daily else [])
        if not daily:
            st.caption(f'{label}: no hay ventas ni pagos registrados.')
    compare_metrics(periods, rows, 'Comparación de ventas completadas y pagos recibidos (COP)',
                    indicators, 'COP', compare=compare, chart_title='Totales de ventas y pagos')
    if not any(timelines):
        return
    for (panel, (label, start, end, _)), timeline in zip(period_panels(periods), timelines, strict=True):
        with period_panel(panel, label, start, end):
            if not timeline:
                st.caption('No hay valores por fecha para este período.')
                continue
            daily = [{'Fecha (Bogotá)': day, 'Indicador': name, 'Valor (COP)': amount}
                     for day, name, amount in timeline]
            rows.extend((label, start, end, 'Fecha', day, name, 'COP', amount) for day, name, amount in timeline)
            heading = 'Ventas y pagos'
            if label == 'Anterior':
                heading += ' · Anterior'
            statistics_chart(heading, daily, {'type': 'point', 'filled': True, 'size': 85}, {
                'x': field('Fecha (Bogotá)', 'temporal', scale={'type': 'utc'}, axis={'format': '%d/%m/%Y'}),
                'y': field('Valor (COP)', 'quantitative'),
                'shape': field('Indicador'), 'color': field('Indicador', scale={'range': ['#C2410C', '#182230']}),
                'tooltip': [field('Fecha (Bogotá)'), field('Indicador'), field('Valor (COP)', 'quantitative')],
            })
            with st.expander(f'Valores por fecha · {label}'):
                st.table(pd.DataFrame(daily))


def profitability_view(periods, rows, *, compare):
    st.caption('Utilidad bruta = ventas completadas − costos directos históricos. Utilidad neta estimada = '
               'bruta − gastos registrados − costos incurridos por cancelación. No es flujo de caja.')
    indicators = []
    for label, _, _, report in periods:
        gross, net = profit(report)
        totals = report['totals']
        incomplete = report['completeness']['incomplete_order_items']
        if incomplete:
            st.warning(f'{label}: hay {incomplete} pedidos entregados con líneas históricas incompletas. '
                       'No se muestran los costos directos ni la utilidad.')
        if totals['completed_orders'] or totals['operating_expenses'] or totals['cancellation_costs']:
            indicators.append([('Costos directos', totals['product_cost'] if not incomplete else None),
                               ('Gastos registrados', totals['operating_expenses']),
                               ('Costos incurridos por cancelación', totals['cancellation_costs']),
                               ('Utilidad bruta', gross), ('Utilidad neta estimada', net)])
        else:
            st.caption(f'{label}: no hay ventas, gastos ni costos de cancelación registrados.')
            indicators.append([])
    compare_metrics(periods, rows, 'Comparación de rentabilidad (COP)', indicators, 'COP',
                    compare=compare, chart_title='Rentabilidad')


def product_labels(names, reports):
    """Keep unique catalog names and reserve all literal labels before adding ID suffixes."""
    names = {**{key: f'Producto {key}' for report in reports for key in report['by_product']}, **names}
    counts = Counter(names.values())
    reserved = set(counts)
    labels = {}
    for key, name in sorted(names.items()):
        label = name
        if counts[name] > 1:
            label = f'{name} (#{key})'
            variant = 2
            while label in reserved:
                label = f'{name} (#{key}; {variant})'
                variant += 1
            reserved.add(label)
        labels[key] = label
    return labels


def ranked_products(report):
    return sorted(report['by_product'].items(), key=lambda item: (-item[1]['quantity'], item[0]))[:10]


def products_view(periods, rows, names):
    labels = product_labels(names, (report for _, _, _, report in periods))
    st.caption('Unidades de pedidos entregados por fecha de entrega. Cero significa que no hay unidades '
               'registradas en esa franja; no mide demanda insatisfecha. Los mapas comparten la misma escala.')
    peak = max((n for _, _, _, report in periods for n in report['sold_by_weekday_hour'].values()), default=1)
    for panel, (label, start, end, report) in period_panels(periods):
        with period_panel(panel, label, start, end):
            if report['completeness']['incomplete_order_items']:
                st.warning('Hay líneas históricas incompletas; el ranking y la demanda incluyen solo unidades registradas.')
            ranked = ranked_products(report)
            if not ranked:
                st.caption('No hay unidades vendidas registradas para este período.')
                continue
            ranking = []
            for key, item in ranked:
                quantity = item['quantity']
                ranking.append({'Producto': labels[key], 'Unidades': quantity})
                rows.append((label, start, end, 'Ranking', key, 'Unidades vendidas', 'unidades', quantity))
            suffix = ' · Anterior' if label == 'Anterior' else ''
            statistics_chart('Más vendidos' + suffix, ranking, {'type': 'bar', 'color': '#C2410C'}, {
                'x': field('Unidades', 'quantitative'), 'y': field('Producto', sort=[r['Producto'] for r in ranking]),
                'tooltip': [field('Producto'), field('Unidades', 'quantitative')],
            })
            st.table(pd.DataFrame(ranking))
            heat = []
            for weekday, day in enumerate(_DAYS):
                for hour in range(24):
                    slot = f'{hour:02d}:00'
                    quantity = report['sold_by_weekday_hour'].get((weekday, hour), 0)
                    heat.append({'Día': day, 'Hora (Bogotá)': slot, 'Unidades': quantity})
                    rows.append((label, start, end, 'Demanda', f'{day} {slot}', 'Unidades vendidas', 'unidades', quantity))
            statistics_chart('Demanda por hora' + suffix, heat, 'rect', {
                                 'x': field('Día', sort=list(_DAYS)), 'y': field('Hora (Bogotá)'),
                                 'color': field('Unidades', 'quantitative', scale={'scheme': 'oranges', 'domain': [0, peak]}),
                                 'tooltip': [field('Día'), field('Hora (Bogotá)'), field('Unidades', 'quantitative')],
                             })
            with st.expander(f'Valores del mapa de demanda · {label}'):
                table = pd.DataFrame(heat).pivot(index='Hora (Bogotá)', columns='Día', values='Unidades')
                st.table(table[list(_DAYS)])


def cancellations_view(periods, rows, *, compare):
    st.caption('Por fecha de cancelación. El valor del pedido, el costo incurrido y el reembolso se muestran '
               'por separado: no son ventas completadas ni pagos recibidos.')
    counts, amounts = [], []
    for label, _, _, report in periods:
        if not report['cancellation_count']:
            st.caption(f'{label}: no hay cancelaciones registradas.')
            counts.append([])
            amounts.append([])
            continue
        totals = report['totals']
        counts.append([('Pedidos cancelados', report['cancellation_count'])])
        amounts.append([('Valor de pedidos cancelados', report['cancelled_value']),
                        ('Costos incurridos', totals['cancellation_costs']),
                        ('Reembolsos registrados', totals['refunds'])])
    compare_metrics(periods, rows, 'Comparación de pedidos cancelados (pedidos)', counts, 'pedidos',
                    compare=compare, chart_title='Pedidos cancelados')
    compare_metrics(periods, rows, 'Comparación de importes por cancelación (COP)', amounts, 'COP',
                    compare=compare, chart_title='Montos de cancelación')


def statistics(service, start, end, report, names):
    category = st.radio('Vista de estadísticas', _CATEGORIES, horizontal=True, key=_CATEGORY_KEY)
    compare = st.checkbox('Comparar con el período anterior de igual duración', value=True, key=_COMPARE_KEY)
    periods = [('Seleccionado', start, end, report)]
    duration = (end - start).days + 1
    if compare and start.toordinal() > duration:
        previous_end = start - timedelta(days=1)
        previous_start = start - timedelta(days=duration)
        with st.spinner('Cargando período anterior…'):
            periods.append(('Anterior', previous_start, previous_end, service.report(previous_start, previous_end)))
    elif compare:
        st.info('El período anterior queda fuera del calendario disponible.')
        compare = False
    st.subheader(category)
    for label, first, last, period_report in periods:
        st.caption(f'Período {label.lower()}: {first:%d/%m/%Y} al {last:%d/%m/%Y}')
        if period_report['completeness']['completion_date_fallbacks']:
            st.caption(f'{label}: {COMPLETION_FALLBACK_CAPTION}')
    rows = []
    if category == 'Productos':
        products_view(periods, rows, names)
    else:
        render = {'Ventas': sales_view, 'Rentabilidad': profitability_view, 'Cancelaciones': cancellations_view}
        render[category](periods, rows, compare=compare)
    if rows:
        st.download_button('Descargar CSV de esta vista sin datos personales',
                           service.statistics_csv(category, rows),
                           file_name='pollosmart-estadisticas.csv', mime='text/csv', on_click='ignore')
    else:
        st.info('No hay registros para esta vista en los períodos consultados.')


COLLECTION_METHODS = {'efectivo': 'Efectivo', 'transferencia': 'Transferencia', 'MIXTO': 'Efectivo y transferencia',
                      'sin método': 'Sin método'}


def collections_view(service, start, end):
    """Outstanding money by method and day; payments are recorded from each order's detail."""
    with st.container(border=True):
        st.subheader('Cobranza pendiente')
        st.caption('Pedidos confirmados y no cancelados que todavía no se cobraron por completo, por fecha de '
                   'confirmación (Bogotá). Registrá cada cobro en el detalle del pedido: «Solo con pago pendiente» '
                   'en Pedidos o Historial los muestra.')
        period = service.collections(start, end)
        overall = service.collections()['due']
        st.caption(f'Por cobrar en todas las fechas: {cop(overall)}')
        if not period['orders']:
            st.info('No hay cobros pendientes en el período.')
            return
        metric_row([('Por cobrar en el período', cop(period['due'])), ('Pedidos', period['orders']),
                    ('Ya entregados sin cobrar', cop(period['delivered_due'])),
                    ('Con comprobante recibido', period['with_receipt'])])
        if period['delivered_orders']:
            st.warning(f"{period['delivered_orders']} pedidos ya entregados todavía no tienen el pago registrado.")
        st.table(pd.DataFrame([{'Método': COLLECTION_METHODS.get(method, method), 'Pedidos': values['orders'],
                                'Por cobrar': cop(values['due'])} for method, values in period['by_method'].items()]))
        with st.expander('Por día'):
            st.table(pd.DataFrame([{'Fecha': day, 'Método': COLLECTION_METHODS.get(method, method),
                                    'Pedidos': values['orders'], 'Por cobrar': cop(values['due'])}
                                   for (day, method), values in period['by_day'].items()]))
        st.download_button('Descargar CSV de cobranza sin datos personales', service.collections_csv(start, end),
                           file_name='pollosmart-cobranza.csv', mime='text/csv', on_click='ignore')


def reports(path, *, finance):
    st.caption('Datos reales de la base de datos SQLite · Hora de Bogotá.')
    today = datetime.now(BOGOTA).date()
    start, end = dates(today)
    if start > end:
        if finance:
            preserve_widgets(_CATEGORY_KEY, _COMPARE_KEY)
        st.warning('La fecha inicial debe ser anterior o igual a la final.')
        return
    service = Analytics(path)
    with st.spinner('Cargando estadísticas…') if finance else nullcontext():
        report = service.report(start, end)
        names = {r['id']: r['name'] for r in Catalog(path).list_products()}
    if finance:
        statistics(service, start, end, report, names)
        collections_view(service, start, end)
        with st.expander('Resumen, informes y registro de gastos'):
            legacy_report(service, today, start, end, report, names, finance=finance)
    else:
        legacy_report(service, today, start, end, report, names, finance=finance)


def legacy_report(service, today, start, end, report, names, *, finance):
    totals = report['totals']
    states = {key: report['by_state'].get(key, 0) for key in STATES if key != 'BORRADOR'}
    sales = totals['completed_sales']
    completed = totals['completed_orders']
    cost = totals['product_cost']
    expenses = totals['operating_expenses']
    losses = totals['cancellation_costs']
    incomplete = report['completeness']['incomplete_order_items']
    gross, net = profit(report)
    margin = f'{net / sales:.1%}' if net is not None and sales else '—'
    st.caption(f'{start:%d/%m/%Y} al {end:%d/%m/%Y} · Bogotá · COP')
    if report['completeness']['completion_date_fallbacks']:
        st.caption(COMPLETION_FALLBACK_CAPTION)
    if not (sum(states.values()) or report['by_date']):
        st.info('Todavía no hay datos para este período.')
    today_states = (report if start == end == today else service.report(today, today))['by_state']
    metric_row([('Pedidos creados hoy', sum(v for k, v in today_states.items() if k != 'BORRADOR')),
                ('Ventas completadas', cop(sales)), ('Costos directos', cop(cost) if not incomplete else 'Incompletos'),
                ('Gastos registrados', cop(expenses))])
    metric_row([('Utilidad bruta', cop(gross)), ('Utilidad neta estimada', cop(net)),
                ('Margen neto estimado', margin), ('Pagos recibidos', cop(totals['payments_received']))])
    metric_row([('Pollos equivalentes', '—' if incomplete else f"{totals['chicken_quarters'] / 4:g}"),
                ('Valor promedio por venta', cop(sales / completed) if completed else '—'),
                ('Ventas completadas (pedidos)', completed)])
    metric_row([(state_label(key), value) for key, value in states.items()])
    if incomplete:
        st.warning(f'Hay {incomplete} pedidos entregados con líneas ausentes o inconsistentes. La utilidad no puede calcularse por completo.')
    st.caption('Las utilidades dependen de los costos y gastos registrados. Un valor cero no demuestra que no existan gastos.')
    daily = [(day, m['completed_sales']) for day, m in report['by_date'].items() if m['completed_orders']]
    labels = product_labels(names, (report,))
    products = [(labels[key], item['quantity']) for key, item in ranked_products(report)]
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
        expense_form(service.path, today)
