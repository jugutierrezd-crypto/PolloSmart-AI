"""Validated reporting periods for the admin tools: a fixed keyword or ISO dates, nothing else.

An invalid period is rejected with a message; it never turns into «all history» on its own.
"""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

BOGOTA = ZoneInfo('America/Bogota')
KEYWORDS = ('todo', 'hoy', 'ayer', 'ultimos_7_dias', 'esta_semana', 'semana_pasada', 'este_mes',
            'mes_pasado', 'este_anio')


class PeriodError(ValueError):
    pass


def today_in_bogota() -> date:
    return datetime.now(BOGOTA).date()


def clean_date(value: str) -> str | None:
    """The value as a real YYYY-MM-DD date, or None."""
    text = (value or '').strip()
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', text):
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def keyword_range(keyword: str, today: date) -> tuple[date | None, date | None]:
    if keyword == 'todo':
        return None, None
    if keyword == 'hoy':
        return today, today
    if keyword == 'ayer':
        return today - timedelta(days=1), today - timedelta(days=1)
    if keyword == 'ultimos_7_dias':
        return today - timedelta(days=6), today
    monday = today - timedelta(days=today.weekday())
    if keyword == 'esta_semana':
        return monday, today
    if keyword == 'semana_pasada':
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if keyword == 'este_mes':
        return today.replace(day=1), today
    if keyword == 'mes_pasado':
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if keyword == 'este_anio':
        return today.replace(month=1, day=1), today
    raise PeriodError(f"No conozco ese período. Usá uno de estos: {', '.join(KEYWORDS)}.")


def resolve(periodo: str = '', fecha_inicio: str = '', fecha_fin: str = '', *,
            today: date) -> tuple[str | None, str | None]:
    """(start, end) as ISO dates; None means unbounded on that side."""
    keyword = (periodo or '').strip().casefold()
    given = [(value or '').strip() for value in (fecha_inicio, fecha_fin)]
    if any(given):
        if keyword not in ('', 'todo'):
            raise PeriodError('Indicá un período o dos fechas, no las dos cosas.')
        start, end = (clean_date(value) if value else None for value in given)
        if (given[0] and not start) or (given[1] and not end):
            raise PeriodError('La fecha no es válida. Usá el formato AAAA-MM-DD, por ejemplo 2026-11-30.')
        if start and end and start > end:
            raise PeriodError('La fecha inicial debe ser anterior o igual a la final.')
        return start, end
    start, end = keyword_range(keyword or 'todo', today)
    return (start and start.isoformat()), (end and end.isoformat())
