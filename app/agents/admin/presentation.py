"""Clear admin answers with simple charts, built only from tool results.

The model chooses which data to consult; every figure, sentence and chart here is computed from that
data, so it cannot invent numbers or draw. Fixed format: direct answer, chart (if it helps), short
detail, and period / unit / source / limitation.
"""
import re
from datetime import date
from textwrap import wrap

import plotly.graph_objects as go

from app.agents.admin.router import named_products
from app.agents.guardrails import CLARITY
from app.agents.guardrails.scope import normalize
from app.order_states import state_name
from app.services.analytics import COLLECTION_METHODS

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


def _span(period) -> str:
    start, end = period.get('start'), period.get('end')
    if start and end:
        return f'el {day(start)}' if start == end else f'del {day(start)} al {day(end)}'
    if start:
        return f'desde el {day(start)}'
    return f'hasta el {day(end)}' if end else 'todo el historial'


def _single(title, value, unit):
    return chart('comparacion', title, [title], [value], unit=unit, axis='')


def _business(question, data):
    period = _span(data['period'])
    orders, sales = data['completed_orders'], data['completed_sales_cop']
    sent = count(orders, 'pedido enviado', 'pedidos enviados')

    def reply(text, spec=None, detail='', unit='COP', limitation='cuenta como venta solo lo enviado.'):
        return _answer(text, spec, detail, _footer(period, unit, limitation))

    if re.search(r'producto|mas vendid|se vende|vendemos mas|rentable', question):
        profit = bool(re.search(r'rentable|margen|gananc|utilidad|deja', question))
        # The most profitable product need not be among the most sold: each question has its own ranking.
        products = data.get('top_margin_products' if profit else 'top_products', data['top_products'])
        if not products:
            return _no_data('No hay productos vendidos en ese periodo.')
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
    if re.search(r'reembols|devol', question) and 'refunds_cop' in data:
        refunds = data['refunds_cop']
        return reply(f'Los reembolsos registrados son {cop(refunds)}.', _single('Reembolsos', refunds, 'COP'),
                     f"Pedidos cancelados: {number(data['cancellation_count'])}.", 'COP',
                     'solo cuenta los reembolsos que registraste.')
    if 'cancel' in question:
        total = data['cancellation_count']
        rate = data.get('cancellation_rate_pct')
        detail = (f"Valor de esos pedidos: {cop(data['cancelled_value_cop'])}. "
                  f"Costo que quedó: {cop(data['cancellation_costs_cop'])}.")
        if rate is not None and re.search(r'tasa|porcentaje|proporcion', question):
            spec = _single('Tasa de cancelación (%)', rate, '%')
            return reply(f"La tasa de cancelación es {number(float(rate))} % ({count(total, 'pedido')}).", spec,
                         detail, '% y COP', 'se mide sobre los pedidos creados en el periodo.')
        spec = chart('comparacion', 'Pedidos cancelados', ['Cancelados'], [total], unit='pedidos', axis='')
        return reply(f"Hubo {count(total, 'cancelación', 'cancelaciones')}.", spec, detail, 'pedidos y COP',
                     'el valor cancelado no es dinero perdido.')
    if (re.search(r'pagos? recibid|recaud|\bcobramos\b|\bcobrado\b|nos (?:han )?pag', question)
            and not re.search(r'falta|por cobrar|sin (?:pagar|cobrar)|pendiente', question)):
        received = data['payments_received_cop']
        return reply(f'Los pagos recibidos son {cop(received)}.', _single('Pagos recibidos', received, 'COP'),
                     f"Falta cobrar: {cop(data['collections_due_cop'])}.", 'COP',
                     'por fecha de cobro; depende de que registres cada pago.')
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
        for phrase, code in (('en preparacion', 'EN_PROCESO'), ('en espera', 'EN_ESPERA')):
            if phrase in question:
                found = states.get(code, 0)
                return reply(f'Hay {count(found, "pedido")} en «{state_name(code)}».',
                             _single(state_name(code), found, 'pedidos'), f'En el periodo hay {number(total)}.',
                             'pedidos', 'muestra el estado actual, no el de ese momento.')
        biggest = max(states, key=states.get)
        title = f'La mayoría está en «{state_name(biggest)}»'
        spec = chart('comparacion', title, names, list(states.values()), unit='pedidos', axis='Estado')
        return reply(f"Hay {count(total, 'pedido')}; {number(states[biggest])} en «{state_name(biggest)}».", spec,
                     '', 'pedidos', 'muestra el estado actual, no el de ese momento.')
    incomplete = data.get('incomplete_order_items')
    unknown = f'hay {count(incomplete or 0, "pedido enviado", "pedidos enviados")} con líneas incompletas.'
    if re.search(r'\bpollos?\b', question) and 'equivalent_chickens' in data:
        chickens = data['equivalent_chickens']
        if chickens is None:
            return _no_data(f'No puedo contar los pollos: {unknown}')
        return reply(f'Salieron {number(float(chickens))} pollos equivalentes.',
                     _single('Pollos equivalentes', chickens, 'pollos'), f'En el periodo hubo {sent}.', 'pollos',
                     'cuatro cuartos suman un pollo.')
    if re.search(r'(?:utilidad|ganancia|margen) brut', question):
        gross = data.get('gross_profit_cop')
        if gross is None:
            return _no_data(f'No puedo calcular la utilidad: {unknown}' if incomplete
                            else 'No hay pedidos enviados en ese periodo.')
        return reply(f'La utilidad bruta es {cop(gross)}.', _single('Utilidad bruta', gross, 'COP'),
                     f'Ventas menos costo de los productos de {sent}.', 'COP', 'no descuenta gastos.')
    costs = (data['product_cost_cop'], data['operating_expenses_cop'], data['cancellation_costs_cop'])
    if re.search(r'en que se va|composicion|desglose|\bcostos?\b', question):
        if incomplete:
            return _no_data(f'No puedo detallar los costos: {unknown}')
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
        if net is None:
            return _no_data(f'No puedo calcular la utilidad: {unknown}' if incomplete
                            else 'No hay movimientos en ese periodo.')
        head = f"La utilidad neta estimada es {cop(net)}"
        head += f' (margen {number(float(margin))} %).' if margin is not None else '.'
        title = 'El negocio dejó ganancia' if net > 0 else 'El negocio dejó pérdida' if net < 0 else \
            'El negocio quedó en cero'
        spec = chart('comparacion', title, ('Ventas', 'Costo de productos', 'Gastos', 'Cancelaciones', 'Utilidad neta'),
                     (sales, *costs, net), unit='COP', axis='Concepto')
        return reply(head, spec, f'Salió de {sent} por {cop(sales)}.', 'COP',
                     'solo descuenta los gastos y costos registrados.')
    ticket = data['average_ticket_cop']
    if re.search(r'ticket|promedio por (?:pedido|venta)', question) and ticket is not None:
        return reply(f'El promedio por pedido es {cop(ticket)}.', _single('Promedio por pedido', ticket, 'COP'),
                     f'Salió de {sent} por {cop(sales)}.')
    spec = chart('comparacion', 'Ventas del periodo', ['Ventas'], [sales], unit='COP', axis='')
    detail = f"Promedio por pedido: {cop(ticket)}." if ticket is not None else ''
    return reply(f'Se vendieron {cop(sales)} en {sent}.', spec, detail)


def _collections(question, data):
    period = _span(data['period'])
    due, orders = data['due_cop'], data['pending_orders']
    everything = f"Por cobrar en todas las fechas: {cop(data['due_all_dates_cop'])}."

    def reply(text, spec=None, detail='', unit='COP'):
        return _answer(text, spec, detail, _footer(period, unit, 'depende de que registres cada pago; las fechas son '
                                                                'las de confirmación del pedido.'))

    if not orders:
        return reply('No hay cobros pendientes en ese periodo.', None, everything)
    owed = f"{cop(due)} en {count(orders, 'pedido')}"
    if 'comprobante' in question:
        with_receipt = data['with_receipt']
        return reply(f"{count(with_receipt, 'pedido pendiente', 'pedidos pendientes')} ya "
                     f"{'tiene' if with_receipt == 1 else 'tienen'} comprobante recibido.",
                     _single('Con comprobante', with_receipt, 'pedidos'), f'Falta cobrar {owed}.', 'pedidos y COP')
    if 'enviad' in question:
        sent_orders, sent_due = data['sent_orders'], data['sent_due_cop']
        return reply(f"Hay {count(sent_orders, 'pedido enviado', 'pedidos enviados')} sin cobrar por {cop(sent_due)}.",
                     _single('Enviados sin cobrar', sent_due, 'COP'), f'En total falta cobrar {owed}.')
    methods = {m['method']: m for m in data['by_method']}
    asked = [m for m in ('efectivo', 'transferencia') if m in question]
    if len(asked) == 1:
        found = methods.get(asked[0], {'due_cop': 0, 'orders': 0})
        return reply(f"Falta cobrar {cop(found['due_cop'])} en {asked[0]} ({count(found['orders'], 'pedido')}).",
                     _single(f'Por cobrar en {asked[0]}', found['due_cop'], 'COP'), f'En total: {owed}.')
    if asked or re.search(r'metodo|forma de pago|medio de pago', question):
        names = [COLLECTION_METHODS.get(m, m) for m in methods]
        values = [m['due_cop'] for m in methods.values()]
        biggest = names[values.index(max(values))]
        spec = chart('comparacion', f'Lo mayor por cobrar es: {biggest}', names, values, unit='COP', axis='Método')
        return reply(f'Falta cobrar {owed}. Lo mayor es con {biggest.lower()}: {cop(max(values))}.', spec, everything)
    if re.search(r'\bdias?\b|fecha', question):
        days = {}
        for row in data['by_day']:
            days[row['date']] = days.get(row['date'], 0) + row['due_cop']
        top = max(days, key=days.get)
        title = f'El día con más por cobrar es el {day(top)}'
        spec = chart('tendencia', title, [day(d) for d in days], list(days.values()), unit='COP', axis='Día')
        omitted = f" No se muestran {data['days_omitted']} registros más antiguos." if data['days_omitted'] else ''
        return reply(f'{title}: {cop(days[top])}.', spec, f'Falta cobrar {owed}.{omitted}')
    return reply(f'Falta cobrar {owed}.', _single('Por cobrar', due, 'COP'),
                 f"Ya enviados sin cobrar: {cop(data['sent_due_cop'])}. {everything}")


def _products(question, data):
    period = _span(data['period'])
    products = data['products']
    if not products:
        return _no_data('No hay productos vendidos en ese periodo.')
    profit = bool(re.search(r'rentable|margen|gananc|utilidad|deja', question))
    key, unit = ('gross_margin_cop', 'COP') if profit else ('units', 'unidades')

    def reply(text, spec=None, detail='', unit=unit, limitation='son ventas por producto, antes de descuentos y '
                                                                'domicilio.'):
        if profit:
            limitation += ' La ganancia no descuenta gastos.'
        return _answer(text, spec, detail, _footer(period, unit, limitation))

    def amount(item):
        return cop(item[key]) if profit else count(item[key], 'unidad', 'unidades')

    named = named_products(question, [p['name'] for p in products])
    if named and 'categor' not in question:
        chosen = [p for p in products if p['name'] in named]
        units, sales = sum(p['units'] for p in chosen), sum(p['sales_cop'] for p in chosen)
        label = ' y '.join(p['name'] for p in chosen[:3])
        spec = chart('comparacion', f'Unidades de {label}', [p['name'] for p in chosen], [p['units'] for p in chosen],
                     unit='unidades', axis='Producto')
        extra = f" Ganancia bruta: {cop(sum(p['gross_margin_cop'] for p in chosen))}." if profit else ''
        return reply(f"De {label} se vendieron {count(units, 'unidad', 'unidades')} por {cop(sales)}.", spec,
                     extra.strip(), 'unidades y COP')
    if re.search(r'\bpollos\b', question) and not profit:
        chickens = data['equivalent_chickens']
        if chickens is None:
            return _no_data('No puedo contar los pollos: hay pedidos con líneas incompletas.')
        return reply(f'Salieron {number(float(chickens))} pollos equivalentes.',
                     _single('Pollos equivalentes', chickens, 'pollos'),
                     f"En total se vendieron {count(data['units_sold'], 'unidad', 'unidades')} de la carta.",
                     'pollos', 'cuatro cuartos suman un pollo.')
    if 'categor' in question:
        categories = data['categories']
        value = 'gross_margin_cop' if profit else 'sales_cop'
        best = max(categories, key=lambda c: c[value])
        title = f"La categoría que más {'deja' if profit else 'vende'} es {best['category']}"
        spec = chart('ranking', title, [c['category'] for c in categories], [c[value] for c in categories],
                     unit='COP', axis='Categoría')
        return reply(f'{title}: {cop(best[value])}.', spec, f"Unidades: {number(best['units'])}.", 'COP',
                     'usa la categoría actual de la carta.')
    for pattern, field, label, axis, title in (
            (r'dia de la semana|que dia|por dia|cada dia', 'units_by_weekday', 'day', 'Día', 'El día'),
            (r'\bhoras?\b|pico', 'units_by_hour', 'hour', 'Hora (Bogotá)', 'La hora')):
        if re.search(pattern, question):
            rows = data[field]
            best = max(rows, key=lambda r: r['units'])
            title = f"{title} con más unidades vendidas es {best[label]}"
            spec = chart('comparacion', title, [r[label] for r in rows], [r['units'] for r in rows],
                         unit='unidades', axis=axis)
            return reply(f"{title}: {count(best['units'], 'unidad', 'unidades')}.", spec, '', 'unidades',
                         'cuenta unidades enviadas, no la demanda que no se pudo atender.')
    ranked = data['most_profitable'] if profit else products
    best = ranked[0]
    title = f"{best['name']} es {'el que más deja' if profit else 'lo más vendido'}"
    spec = chart('ranking', title, [p['name'] for p in ranked], [p[key] for p in ranked], unit=unit, axis='Producto')
    return reply(f'{title}: {amount(best)}.', spec,
                 f"En total se vendieron {count(data['units_sold'], 'unidad', 'unidades')}.")


def _daily(question, data):
    period = _span(data['period'])
    days = data['days']
    if not days:
        return _no_data('No hay ventas ni pagos en ese periodo.')
    payments = bool(re.search(r'pago|recaud|cobr', question))
    key, noun = (('payments_received_cop', 'Pagos') if payments else ('completed_sales_cop', 'Ventas'))
    best = max(days, key=lambda d: d[key])
    title = f"El día con más {noun.lower()} fue el {day(best['date'])}"
    spec = chart('tendencia', title, [day(d['date']) for d in days], [d[key] for d in days], unit='COP', axis='Día')
    detail = f"{noun} del periodo: {cop(data[key])}."
    if data['days_omitted']:
        detail += f" La gráfica deja fuera {data['days_omitted']} días más antiguos."
    return _answer(f'{title}: {cop(best[key])}.', spec, detail,
                   _footer(period, 'COP', 'las ventas van por fecha de envío y los pagos por fecha de cobro.'))


def _compared(question, data):
    now, before = data['selected'], data['previous']
    for pattern, key, noun, unit in (
            (r'cancel', 'cancellation_count', 'Las cancelaciones', 'pedidos'),
            (r'utilidad|gananc|margen|\bgan[aeo]', 'net_profit_cop', 'La utilidad neta', 'COP'),
            (r'pago|recaud|cobr', 'payments_received_cop', 'Los pagos recibidos', 'COP'),
            (r'^(?!.*(?:venta|vend)).*\bpedidos?\b', 'completed_orders', 'Los pedidos enviados', 'pedidos'),
            (r'', 'completed_sales_cop', 'Las ventas', 'COP')):
        if re.search(pattern, question):
            break
    value, previous = now[key], before[key]
    if value is None or previous is None:
        return _no_data('No puedo calcular la utilidad de los dos periodos.')
    singular = noun == 'La utilidad neta'
    word = ('subió' if singular else 'subieron') if value > previous else \
        ('bajó' if singular else 'bajaron') if value < previous else ('no cambió' if singular else 'no cambiaron')
    title = f'{noun} {word} frente al periodo anterior'
    spec = chart('comparacion', title, ('Periodo anterior', 'Periodo elegido'), (previous, value), unit=unit,
                 axis='Periodo')
    detail = f'Diferencia: {formatted(value - previous, unit)}.'
    if previous > 0:
        detail += f' Cambio: {number(round((value - previous) / previous * 100.0, 1))} %.'
    period = (f"{_span(data['period'])}, comparado con "
              f"{_span({'start': before['start'], 'end': before['end']})}")
    return _answer(f'{title}: {formatted(value, unit)} frente a {formatted(previous, unit)}.', spec, detail,
                   _footer(period, unit, 'son periodos de igual duración, no necesariamente con los mismos días de '
                                         'la semana.'))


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
             'segmentar_clientes': _segments, 'patrones_de_compra': _patterns, 'cobranza': _collections,
             'productos': _products, 'ventas_por_dia': _daily, 'comparar_periodos': _compared}
_TOPICS = (
    ('predecir_demanda', r'se esperan?\b|esperad|pronostic|proxim|predic|demanda|vendremos|vamos a vender'),
    ('segmentar_clientes', r'segment|perfil|k-?means|\bpca\b|grupos? de clientes|tipos? de clientes'),
    ('patrones_de_compra', r'junt|combina|patron|atipic|inusual'),
    ('resumen_mensual', r'mes a mes|evolu|tendencia|mensual|por mes'),
    ('comparar_periodos', r'compar|frente al?|versus|\bvs\b|respecto'),
    ('cobranza', r'cobr|deben|por pagar|sin pagar|pendiente|comprobante'),
    ('ventas_por_dia', r'por dia|cada dia|diari|que dia|mejor dia'),
    ('productos', r'producto|categor|pollo|rentable|vendid|unidades|demanda|dia de la semana'),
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
    if data.get('status') == 'invalid_period':
        return _answer(data['reason'], footer=f'Fuente: {SOURCE}.')
    if data.get('status', 'ok') != 'ok':
        return _no_data(data.get('reason', ''))
    return _BUILDERS[tool](normalize(question), data)
