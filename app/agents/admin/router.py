"""Choose the admin tool and period for clear questions, without calling any model.

Conservative on purpose: whatever it does not fully understand (an unknown time expression, a filter the
data cannot apply, an open question) returns None and goes to the model.
"""
import calendar
import re
from datetime import date

from app.agents.guardrails.scope import normalize

_MONTHS = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
           'noviembre', 'diciembre')
_GENERIC = frozenset({'porcion', 'personal', 'familiar', 'con', 'del', 'las', 'los'})

# Open questions and filters that no tool can apply.
_OPEN = re.compile(r'\b(?:por que|deberi\w*|convien\w*|recomend\w*|que hago|explica\w*|ayudame|'
                   r'como (?:puedo|hago|mejoro|mejorar|subo|subir|bajo|bajar|aumento|aumentar|reduzco|reducir))\b')
_UNSUPPORTED = re.compile(r'\b(?:domicilios?|descuentos?|empleados?|nomina|impuestos?|iva|meta|presupuesto|'
                          r'barrios?|direccion\w*|observacion\w*|nuev[oa]s?)\b')
_PERIODS = (
    ('ultimos_7_dias', r'\b(?:(?:en )?(?:los |las )?ultimos (?:7|siete) dias|(?:la )?ultima semana)\b'),
    ('semana_pasada', r'\b(?:la )?semana (?:pasada|anterior)\b'),
    ('esta_semana', r'\b(?:esta semana|(?:de|en) la semana|semana actual)\b'),
    ('mes_pasado', r'\b(?:el |del )?mes (?:pasado|anterior)\b'),
    ('este_mes', r'\b(?:este mes|(?:del|en el) mes|mes actual)\b'),
    ('este_anio', r'\b(?:este ano|(?:del|en el) ano|ano actual)\b'),
    ('hoy', r'\b(?:de |el dia de )?hoy\b'),
    ('ayer', r'\b(?:de )?ayer\b'),
    ('todo', r'\b(?:en total|historic\w*|(?:todo el|en el) historial|desde siempre|todas las fechas)\b'),
)
# Anything about time that is still there after reading the period means we did not understand it.
_TIME = re.compile(r'\b(?:semanas?|mes|meses|anos?|dias?|hoy|ayer|anteayer|antier|manana|noche|tarde|ultim[oa]s?|'
                   r'pasad[oa]s?|anterior\w*|proxim\w*|trimestre|semestre|quincena|desde|hasta|entre|hace|lunes|'
                   r'martes|miercoles|jueves|viernes|sabados?|domingos?|navidad|temporada|\d+|' +
                   '|'.join(_MONTHS) + r')\b')


def _words(text: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith('s') else w for w in re.findall(r'[a-z0-9]+', normalize(text))}


def named_products(question: str, names) -> list[str]:
    """Catalog names whose every distinctive word appears in the question."""
    said = _words(question)
    found = []
    for name in names:
        wanted = {w for w in _words(name) if len(w) >= 3 and w not in _GENERIC}
        if wanted and wanted <= said:
            found.append(name)
    return found


def _extract_period(text: str, today: date) -> tuple[dict, str, list[str]]:
    """(tool arguments, text without the period, keywords found)."""
    args, found = {}, []
    text = re.sub(r'\b(dias?) de la semana\b', r'\1_semanal', text)  # A weekday, not «this week».
    dates = re.findall(r'\b\d{4}-\d{1,2}-\d{1,2}\b', text)
    if dates:
        if len(dates) == 1 and re.search(rf'\bdesde (?:el )?{dates[0]}', text):
            args = {'fecha_inicio': dates[0]}
        elif len(dates) == 1 and re.search(rf'\bhasta (?:el )?{dates[0]}', text):
            args = {'fecha_fin': dates[0]}
        else:
            args = {'fecha_inicio': dates[0], 'fecha_fin': dates[-1] if len(dates) == 2 else dates[0]}
        if len(dates) <= 2:
            text = re.sub(r'\b(?:(?:desde|hasta|entre|del?|al?|el|y) )*\d{4}-\d{1,2}-\d{1,2}\b', ' ', text)
    for keyword, pattern in _PERIODS:
        text, hits = re.subn(pattern, ' ', text)
        if hits:
            found.append(keyword)
    months = re.findall(rf"\b(?:en|de|durante) ({'|'.join(_MONTHS)})\b(?! (?:de|del) \d)", text)
    if len(months) == 1 and not args and not found:
        number = _MONTHS.index(months[0]) + 1
        year = today.year if number <= today.month else today.year - 1
        args = {'fecha_inicio': date(year, number, 1).isoformat(),
                'fecha_fin': date(year, number, calendar.monthrange(year, number)[1]).isoformat()}
        text = re.sub(rf'\b(?:en|de|durante) {months[0]}\b', ' ', text)
    return args, text, found


def route(question: str, today: date, product_names=()) -> tuple[str, dict] | None:
    """(tool, arguments) for a clear question, or None to let the model handle it."""
    text = re.sub(r'\s+', ' ', re.sub(r'[¿?¡!,.;:()«»"\']', ' ', normalize(question))).strip()
    if _OPEN.search(text) or _UNSUPPORTED.search(text):
        return None

    def plain(*phrases):
        """No time expression left once the phrases that belong to the topic are removed."""
        rest = text
        for phrase in phrases:
            rest = re.sub(phrase, ' ', rest)
        return not _TIME.search(rest)

    forecast = r'\b(?:se esperan?|esperad[oa]s?|pronostic\w*|predic\w*|vendremos|vamos a vender|proxim\w*)\b'
    if re.search(forecast, text):
        horizon = 30
        if match := re.search(r'\bproxim[oa]s (\d{1,2}) dias\b', text):
            horizon = int(match[1])
        elif re.search(r'\bproxima semana\b', text):
            horizon = 7
        known = (r'\bproxim[oa]s \d{1,2} dias\b', r'\bproxima semana\b', r'\b(?:el )?proximo mes\b',
                 r'\b(?:el )?mes que viene\b', r'\bsiguiente mes\b')
        return ('predecir_demanda', {'dias_horizonte': horizon}) if plain(*known) else None
    if re.search(r'segment|perfil|k-?means|\bpca\b|(?:grupos?|tipos?) de clientes', text):
        return ('segmentar_clientes', {'k': 0}) if plain() else None
    if re.search(r'\bjuntos?\b|combina\w*|atipic|inusual|fuera de lo normal', text):
        return ('patrones_de_compra', {'top_n': 6}) if plain(r'\bdias? (?:atipic\w*|inusual\w*|raros?)',
                                                             r'\bdias? fuera de lo normal') else None
    if re.search(r'mes a mes|evolu\w*|mensual\w*|por mes\b|cada mes\b', text):
        return ('resumen_mensual', {}) if plain(r'mes a mes', r'por mes\b', r'cada mes\b') else None

    args, rest, found = _extract_period(text, today)
    comparing = bool(re.search(r'\bcompar\w*|\bfrente al?\b|\bversus\b|\bvs\b|\brespecto\b', rest + ' ' + text))
    if comparing:
        # «este mes contra el mes pasado» and «comparado con el mes pasado» both mean this month vs. before.
        pairs = {'semana_pasada': 'esta_semana', 'mes_pasado': 'este_mes'}
        found = sorted({pairs.get(k, k) for k in found})
        rest = re.sub(r'\b(?:el |la |con el |con la )?(?:periodo|semana|mes) anterior\b', ' ', rest)
    if len(found) > 1 or (found and args):
        return None
    if found and found[0] != 'todo':
        args = {'periodo': found[0]}

    by_weekday = r'\bdias? de la semana\b'
    by_date = r'\bpor dia\b|\bcada dia\b|\bdiari[oa]s?\b|\bque dia\b|\bmejor(?:es)? dias?\b|\bdia a dia\b'
    topic_phrases = (by_weekday, by_date, r'\bpor hora\b')
    for phrase in topic_phrases:
        rest = re.sub(phrase, ' ', rest)
    if _TIME.search(rest):
        return None

    if comparing:
        return 'comparar_periodos', args
    due = re.search(r'\bpor cobrar\b|\bfalta\w* (?:por )?cobrar\b|\bsin (?:pagar|cobrar)\b|\bdeben?\b|\bpor pagar\b|'
                    r'\bpagos? pendientes?\b|\bpendientes? de (?:pago|cobro)\b|\bcobranza\b|\bcomprobantes?\b', text)
    if due:
        return 'cobranza', args
    if re.search(r'\bgastos?\b', rest) and re.search(r'categor|\bgastos? (?:de|en|por) (?!total)\w', rest):
        return None  # Expenses cannot be filtered by category or concept.
    if re.search(r'\bpendientes?\b', rest):
        return None  # «pedidos pendientes» may mean waiting orders or unpaid ones.
    if re.search(by_weekday, text) or re.search(r'\bdemanda\b', rest):
        return 'productos', args
    if re.search(by_date, text):
        return 'ventas_por_dia', args
    if re.search(r'\bhoras?\b|\bpico\b', rest):
        return 'resumen_negocio', args
    if (re.search(r'\bproductos?\b|categor|\bpollos?\b|\brentables?\b|mas vendid|se vend\w+ mas|'
                  r'(?:vendemos|vendimos) mas|\bunidades\b', rest) or named_products(rest, product_names)):
        return 'productos', args
    if re.search(r'\b(?:vend\w*|ventas?|ingresos?|factur\w*|utilidad\w*|ganancias?|ganamos|gane|ganado|'
                 r'perdi\w*|margen\w*|gastos?|costos?|cancel\w*|reembols\w*|devol\w*|ticket|pagos?|pedidos?|'
                 r'plata|dinero|recaud\w*|cobramos|cobrado|rentabilidad)\b', rest):
        return 'resumen_negocio', args
    return None
