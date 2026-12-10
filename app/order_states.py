"""Single source for the order state names shown to customers (bot) and to the restaurant (panel).

Internal codes stay in Spanish upper case in SQLite; only these display names change.
"""

STATE_NAMES = {
    'BORRADOR': 'Sin confirmar',
    'EN_ESPERA': 'En espera',
    'EN_PROCESO': 'En preparación',
    'ENVIADO': 'Enviado',
    'CANCELADO': 'Cancelado',
}


def state_name(code):
    return STATE_NAMES.get(code, code)
