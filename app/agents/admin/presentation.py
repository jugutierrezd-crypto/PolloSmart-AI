"""Clear admin answers with simple charts, built only from tool results.

The model chooses which data to consult; every figure, sentence and chart here is computed from that
data, so it cannot invent numbers or draw. Fixed format: direct answer, chart (if it helps), short
detail, and period / unit / source / limitation.
"""
import re
from datetime import date
from textwrap import wrap

import plotly.graph_objects as go

from app.agents.guardrails import CLARITY
from app.agents.guardrails.scope import normalize
from app.order_states import state_name

COLOR = '#AD3B0B'
PIE_COLORS = ('#AD3B0B', '#1D4E89', '#4A5568', '#8A6100')
PIE_PATTERNS = ('', '/', '.', 'x')  # So that slices never depend on color alone.
MAX_BARS = 10
SOURCE = 'registros de PolloSmart'
_MONTHS = ('ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic')


def number(value) -> str:
    """1234567 -> «1.234.567», 12.5 -> «12,5»."""
    if isinstance(value, float) and not value.is_integer():
        return f'{value:,.1f}'.translate(str.maketrans(',.', '.,'))
    return f'{int(value):,}'.replace(',', '.')


def cop(value) -> str:
    return f"{'-' if value < 0 else ''}${number(abs(int(round(value))))}"


def day(value) -> str:
    """«2026-11-30» -> «30 nov 2026»."""
    if not value:
        return 'sin fecha'
    parsed = date.fromisoformat(str(value)[:10])
    return f'{parsed.day} {_MONTHS[parsed.month - 1]} {parsed.year}'


def month(value: str) -> str:
    year, number_ = value.split('-')[:2]
    return f'{_MONTHS[int(number_) - 1]} {year}'


def count(value, singular: str, plural: str | None = None) -> str:
    return f'{number(value)} {singular if value == 1 else plural or singular + "s"}'


def choose_chart(shape: str, values) -> str:
    """Deterministic chart type: 'tendencia', 'comparacion', 'ranking' or 'composicion'."""
    if not values:
        return 'none'
    if len(values) == 1:
        return 'card'
    if shape == 'composicion':
        if len(values) <= 4 and min(values) >= 0 and sum(values) > 0:
            return 'pie'
        return 'barh'
    return {'tendencia': 'line', 'comparacion': 'bar', 'ranking': 'barh'}[shape]


def top_with_others(labels, values, limit: int = MAX_BARS):
    """Largest first; beyond the limit the rest is added up as «Otros»."""
    pairs = sorted(zip(labels, values), key=lambda pair: pair[1], reverse=True)
    if len(pairs) > limit:
        pairs = pairs[:limit - 1] + [('Otros', sum(v for _, v in pairs[limit - 1:]))]
    return [label for label, _ in pairs], [value for _, value in pairs]


def chart(shape, title, labels, values, *, unit, axis):
    """Chart description (plain data, testable) or None when there is nothing to draw."""
    labels, values = list(labels), list(values)
    if shape == 'ranking':
        labels, values = top_with_others(labels, values)
    kind = choose_chart(shape, values)
    if kind == 'none' or (len(values) > 1 and not any(values)):
        return None
    return {'kind': kind, 'title': title, 'labels': [str(label) for label in labels], 'values': values,
            'unit': unit, 'axis': axis}


def formatted(value, unit) -> str:
    return cop(value) if unit == 'COP' else number(value)


def build_figure(spec: dict) -> go.Figure:
    """Plotly figure for line, bar, barh and pie specs. Cards are shown with st.metric instead."""
    kind, values, unit = spec['kind'], spec['values'], spec['unit']
    labels = ['<br>'.join(wrap(label, 18)) or label for label in spec['labels']]
    text = [formatted(v, unit) for v in values]
    value_axis = f'{unit}'
    if kind == 'line':
        trace = go.Scatter(x=labels, y=values, mode='lines+markers+text', text=text, textposition='top center',
                           line={'color': COLOR, 'width': 3}, marker={'size': 9})
        axes = (spec['axis'], value_axis)
    elif kind == 'bar':
        trace = go.Bar(x=labels, y=values, text=text, textposition='auto', marker_color=COLOR)
        axes = (spec['axis'], value_axis)
    elif kind == 'barh':
        trace = go.Bar(x=values[::-1], y=labels[::-1], orientation='h', text=text[::-1], textposition='auto',
                       marker_color=COLOR)
        axes = (value_axis, spec['axis'])
    elif kind == 'pie':
        trace = go.Pie(labels=labels, values=values, textinfo='label+percent', textposition='inside', sort=False,
                       marker={'colors': PIE_COLORS[:len(values)], 'pattern': {'shape': PIE_PATTERNS[:len(values)]}})
        axes = None
    else:
        raise ValueError(f'Unknown chart kind: {kind}')
    figure = go.Figure(trace)
    height = max(320, 36 * len(values) + 160) if kind == 'barh' else 340
    figure.update_layout(title={'text': '<br>'.join(wrap(spec['title'], 38)), 'font': {'size': 15}},
                         height=height, margin={'l': 10, 'r': 10, 't': 80, 'b': 10}, showlegend=False,
                         separators=',.', dragmode=False, font={'size': 13})
    if axes:
        figure.update_xaxes(title_text=axes[0], automargin=True)
        figure.update_yaxes(title_text=axes[1], automargin=True)
        category = figure.update_yaxes if kind == 'barh' else figure.update_xaxes
        category(type='category')
    return figure


def _footer(period, unit, limitation) -> str:
    return f'Periodo: {period}. Unidad: {unit}. Fuente: {SOURCE}. Ojo: {limitation}'


def _answer(text, spec=None, detail='', footer=''):
    return {'answer': text, 'chart': spec, 'detail': detail, 'footer': footer}


def _no_data(reason=''):
    return _answer(f"{CLARITY['sin_datos']} {reason}".strip(), footer=f'Fuente: {SOURCE}.')


def _forecast(question, data):
    money = bool(re.search(r'venta|vend|plata|ingreso|dinero|factur', question))
    days, window = data['horizon_days'], data['last_equivalent_window_days']
    expected = data['predicted_sales_cop' if money else 'predicted_orders']
    before = data['last_window_sales_cop' if money else 'last_window_orders']
    unit = 'COP' if money else 'pedidos'
    period = f"del {day(data['forecast_start'])} al {day(data['forecast_end'])}"
    head = (f"Se esperan {cop(expected) + ' en ventas' if money else count(expected, 'pedido')} {period}.")
    if not money:
        head += f" Las ventas esperadas son {cop(data['predicted_sales_cop'])}."
    word = 'más' if expected > before else 'menos' if expected < before else 'lo mismo'
    spec = chart('comparacion', f'Se espera {word} que en los últimos {window} días',
                 (f'Últimos {window} días', f'Próximos {days} días'), (before, expected), unit=unit, axis='Periodo')
    detail = f"Promedio esperado: {number(data['daily_avg_orders'])} pedidos por día."
    weekend, weekday = data.get('weekend_avg_orders'), data.get('weekday_avg_orders')
    if weekend is not None and weekday is not None:
        detail += f' De viernes a domingo: {number(weekend)}; de lunes a jueves: {number(weekday)}.'
    error = data.get('validation', {}).get('orders_mae')
    limitation = 'es una estimación, no un resultado seguro.'
    if error is not None:
        limitation += f' Al probarla con días pasados se equivocó en {number(error)} pedidos por día en promedio.'
    if window != days:
        limitation += ' Los dos periodos comparados no duran lo mismo.'
    return _answer(head, spec, detail, _footer(period, unit, limitation))


def _monthly(question, data):
    months = data['months']
    if not months:
        return _no_data()
    if 'cancel' in question:
        key, unit, noun = 'cancelled_orders', 'pedidos', 'cancelaciones'
    elif re.search(r'venta|vend|plata|ingreso|dinero|factur', question):
        key, unit, noun = 'completed_sales_cop', 'COP', 'ventas'
    else:
        key, unit, noun = 'completed_orders', 'pedidos', 'pedidos enviados'
    last = months[-1]
    if noun == 'cancelaciones':
        head = f"En {month(last['month'])} hubo {count(last[key], 'cancelación', 'cancelaciones')}."
    else:
        head = (f"En {month(last['month'])} hubo "
                f"{count(last['completed_orders'], 'pedido enviado', 'pedidos enviados')} "
                f"por {cop(last['completed_sales_cop'])}.")
    title = f"{noun.capitalize()} de {month(last['month'])}: {formatted(last[key], unit)}"
    if len(months) > 1:
        previous = months[-2]
        word = 'subieron' if last[key] > previous[key] else 'bajaron' if last[key] < previous[key] else 'no cambiaron'
        article = 'Los' if noun == 'pedidos enviados' else 'Las'
        title = f"{article} {noun} {word} frente a {month(previous['month'])}"
        head += f" Antes, en {month(previous['month'])}: {formatted(previous[key], unit)}" \
                f"{' ' + noun if noun == 'pedidos enviados' else ''}."
    spec = chart('tendencia', title, [month(m['month']) for m in months], [m[key] for m in months],
                 unit=unit, axis='Mes')
    detail = (f"Ticket promedio del último mes: {cop(last['avg_ticket_cop'])}. "
              f"Cancelados: {number(last['cancelled_orders'])}.")
    period = f"del {day(data['history_start'])} al {day(data['history_end'])}"
    return _answer(head, spec, detail,
                   _footer(period, unit, 'el primer y el último mes pueden estar incompletos.'))


def _business(question, data):
    start, end = data['period']['start'], data['period']['end']
    period = f'del {day(start)} al {day(end)}' if start and end else 'todo el historial'
    orders, sales = data['completed_orders'], data['completed_sales_cop']
    sent = count(orders, 'pedido enviado', 'pedidos enviados')

    def reply(text, spec=None, detail='', unit='COP', limitation='cuenta como venta solo lo enviado.'):
        return _answer(text, spec, detail, _footer(period, unit, limitation))

    if re.search(r'producto|mas vendid|se vende|vendemos mas|rentable', question):
        products = data['top_products']
        if not products:
            return _no_data('No hay productos vendidos en ese periodo.')
        profit = bool(re.search(r'rentable|margen|gananc|utilidad|deja', question))
        key, unit = ('gross_margin_cop', 'COP') if profit else ('units', 'unidades')
        best = max(products, key=lambda p: p[key])
        amount = cop(best[key]) if profit else count(best[key], 'unidad', 'unidades')
        title = f"{best['name']} es {'el que más deja' if profit else 'lo más vendido'}"
        head = f"{title}: {amount}."
        spec = chart('ranking', title, [p['name'] for p in products], [p[key] for p in products],
                     unit=unit, axis='Producto')
        return reply(head, spec, f'En el periodo hubo {sent}.', unit,
                     'solo muestra los productos principales.' + (' La ganancia no descuenta gastos.' if profit else ''))
    if re.search(r'\bhoras?\b|pico', question):
        peaks = sorted(data['peak_hours'], key=lambda p: p['hour'])
        if not peaks:
            return _no_data('No hay pedidos en ese periodo.')
        best = max(peaks, key=lambda p: p['orders'])
        title = f"La hora con más pedidos es {best['hour']}"
        spec = chart('comparacion', title, [p['hour'] for p in peaks], [p['orders'] for p in peaks],
                     unit='pedidos', axis='Hora (Bogotá)')
        return reply(f"{title}: {count(best['orders'], 'pedido')}.", spec, '', 'pedidos',
                     'solo muestra las horas con más pedidos.')
    if 'cancel' in question:
        total = data['cancellation_count']
        spec = chart('comparacion', 'Pedidos cancelados', ['Cancelados'], [total], unit='pedidos', axis='')
        detail = (f"Valor de esos pedidos: {cop(data['cancelled_value_cop'])}. "
                  f"Costo que quedó: {cop(data['cancellation_costs_cop'])}.")
        return reply(f"Hubo {count(total, 'cancelación', 'cancelaciones')}.", spec, detail, 'pedidos y COP',
                     'el valor cancelado no es dinero perdido.')
    if re.search(r'cobr|deben|por pagar|pendiente', question):
        due = data['collections_due_cop']
        spec = chart('comparacion', 'Dinero por cobrar', ['Por cobrar'], [due], unit='COP', axis='')
        return reply(f"Falta cobrar {cop(due)} en {count(data['collections_pending_orders'], 'pedido')}.", spec,
                     f"Pagos recibidos: {cop(data['payments_received_cop'])}.", 'COP',
                     'depende de que registres cada pago.')
    if re.search(r'\bestados?\b|en preparacion|en espera', question):
        states = data['orders_by_state']
        if not states:
            return _no_data('No hay pedidos en ese periodo.')
        names = [state_name(code) for code in states]
        total = sum(states.values())
        biggest = max(states, key=states.get)
        title = f'La mayoría está en «{state_name(biggest)}»'
        spec = chart('comparacion', title, names, list(states.values()), unit='pedidos', axis='Estado')
        return reply(f"Hay {count(total, 'pedido')}; {number(states[biggest])} en «{state_name(biggest)}».", spec,
                     '', 'pedidos', 'muestra el estado actual, no el de ese momento.')
    costs = (data['product_cost_cop'], data['operating_expenses_cop'], data['cancellation_costs_cop'])
    if re.search(r'en que se va|composicion|desglose|\bcostos?\b', question):
        total = sum(costs)
        if not total:
            return _no_data('No hay costos ni gastos registrados en ese periodo.')
        parts = ('Costo de productos', 'Gastos', 'Cancelaciones')
        biggest = parts[costs.index(max(costs))]
        spec = chart('composicion', f'Lo que más pesa: {biggest.lower()}', parts, costs, unit='COP', axis='Concepto')
        return reply(f'Los costos y gastos suman {cop(total)}. Lo que más pesa: {biggest.lower()}.', spec,
                     '', 'COP', 'solo cuenta lo que está registrado.')
    if 'gasto' in question:
        spent = data['operating_expenses_cop']
        spec = chart('comparacion', 'Gastos registrados', ['Gastos'], [spent], unit='COP', axis='')
        return reply(f'Los gastos registrados son {cop(spent)}.', spec, '', 'COP', 'solo cuenta lo que registraste.')
    if not orders and not any(costs):
        return _no_data('No hay pedidos enviados en ese periodo.')
    if re.search(r'utilidad|gananc|margen|\bgan[aeo]|perd|rentab', question):
        net, margin = data['net_profit_cop'], data['net_margin_pct']
        head = f"La utilidad neta estimada es {cop(net)}"
        head += f' (margen {number(float(margin))} %).' if margin is not None else '.'
        title = 'El negocio dejó ganancia' if net > 0 else 'El negocio dejó pérdida' if net < 0 else \
            'El negocio quedó en cero'
        spec = chart('comparacion', title, ('Ventas', 'Costo de productos', 'Gastos', 'Cancelaciones', 'Utilidad neta'),
                     (sales, *costs, net), unit='COP', axis='Concepto')
        return reply(head, spec, f'Salió de {sent} por {cop(sales)}.', 'COP',
                     'solo descuenta los gastos y costos registrados.')
    ticket = data['average_ticket_cop']
    spec = chart('comparacion', 'Ventas del periodo', ['Ventas'], [sales], unit='COP', axis='')
    detail = f"Promedio por pedido: {cop(ticket)}." if ticket is not None else ''
    return reply(f'Se vendieron {cop(sales)} en {sent}.', spec, detail)


def _segments(question, data):
    segments = data['segments']
    if not segments:
        return _no_data()
    names = [f"{s['label']} (grupo {i})" for i, s in enumerate(segments, 1)]
    best = max(range(len(segments)), key=lambda i: segments[i]['revenue_cop'])
    top = segments[best]
    title = f'«{names[best]}» es el grupo que más compra'
    head = f"{title}: {cop(top['revenue_cop'])} ({number(float(top['revenue_pct']))} % del total)."
    spec = chart('ranking', title, names, [s['revenue_cop'] for s in segments], unit='COP', axis='Grupo')
    detail = (f"Son {count(top['customers'], 'cliente')}. Cada uno hizo en promedio "
              f"{number(float(top['frequency']))} pedidos, de {cop(top['avg_ticket'])} en promedio.")
    footer = _footer('todo el historial', 'COP',
                     f"los grupos son aproximados y salen de {count(data['customers_analyzed'], 'cliente')}.")
    return _answer(head, spec, detail, footer)


def _patterns(question, data):
    odd = data['anomalous_days']
    if re.search(r'atipic|raro|inusual|fuera de lo normal', question) and not re.search(r'junt', question):
        if not odd:
            return _answer('No hubo días fuera de lo normal.', footer=_footer('todo el historial', 'pedidos',
                                                                              'compara días parecidos.'))
        first = odd[0]
        title = f"El día más fuera de lo normal fue el {day(first['date'])}"
        shown = sorted(odd, key=lambda a: a['date'])
        spec = chart('comparacion', title, [day(a['date']) for a in shown], [a['orders'] for a in shown],
                     unit='pedidos', axis='Día')
        head = f"{title}: {count(first['orders'], 'pedido')}, cuando lo normal son {number(first['expected_avg'])}."
        return _answer(head, spec, '', _footer('todo el historial', 'pedidos', 'compara días parecidos entre sí.'))
    pairs = data['top_associations']
    if not pairs:
        return _no_data('Ningún par de productos se repite lo suficiente.')
    names = [f"{p['product_a']} + {p['product_b']}" for p in pairs]
    best = max(range(len(pairs)), key=lambda i: pairs[i]['co_occurrences'])
    title = f'Lo que más se pide junto: {names[best]}'
    head = f"{title} ({count(pairs[best]['co_occurrences'], 'pedido')})."
    spec = chart('ranking', title, names, [p['co_occurrences'] for p in pairs], unit='pedidos', axis='Productos')
    detail = (f"Está en el {number(float(pairs[best]['support_pct']))} % de "
              f"{count(data['orders_analyzed'], 'pedido')} analizados.")
    if odd:
        detail += f" Además hubo {count(len(odd), 'día')} fuera de lo normal."
    return _answer(head, spec, detail, _footer('todo el historial', 'pedidos', 'que se pidan juntos no explica por qué.'))


_BUILDERS = {'predecir_demanda': _forecast, 'resumen_mensual': _monthly, 'resumen_negocio': _business,
             'segmentar_clientes': _segments, 'patrones_de_compra': _patterns}
_TOPICS = (
    ('predecir_demanda', r'se esperan?\b|esperad|pronostic|proxim|predic|demanda|vendremos|vamos a vender'),
    ('segmentar_clientes', r'segment|perfil|k-?means|\bpca\b|grupos? de clientes|tipos? de clientes'),
    ('patrones_de_compra', r'junt|combina|patron|atipic|inusual'),
    ('resumen_mensual', r'mes a mes|evolu|tendencia|mensual|por mes'),
)


def select_tool(question: str, used) -> str:
    """Which of the consulted tools answers this question (the business summary otherwise)."""
    norm = normalize(question)
    for tool, pattern in _TOPICS:
        if tool in used and re.search(pattern, norm):
            return tool
    if 'resumen_negocio' in used:
        return 'resumen_negocio'
    return next((tool for tool in used if tool in _BUILDERS), '')


def compose(question: str, trace: list[dict]) -> dict | None:
    """Fixed-format answer for the consulted data, or None when there is nothing to build it from."""
    tool = select_tool(question, [item['tool'] for item in trace])
    if not tool:
        return None
    data = next(item['data'] for item in reversed(trace) if item['tool'] == tool)
    if data.get('status', 'ok') != 'ok':
        return _no_data(data.get('reason', ''))
    return _BUILDERS[tool](normalize(question), data)
