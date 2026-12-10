"""Optional intent provider. The model never receives tool objects or executes code."""
import json
from pathlib import Path
from typing import Protocol

SKILLS = ('atencion', 'carta', 'pedidos', 'datos', 'domicilio', 'cancelaciones', 'seguridad')


def load_skills():
    root = Path(__file__).resolve().parents[2] / 'skills' / 'customer'
    return {name: json.loads((root / f'{name}.json').read_text(encoding='utf-8')) for name in SKILLS}


class IntentProvider(Protocol):
    async def interpret(self, *, message: str, instructions: tuple[str, ...], catalog: list[dict]) -> object:
        """Return a JSON-decoded intent, not prose or executable tool calls."""
        ...


def _valid_proposal(product_id, quantity, catalog):
    return (type(product_id) is int and type(quantity) is int and 1 <= quantity <= 99
            and any(p['id'] == product_id for p in catalog))


def validate_intent(value, catalog):
    if not isinstance(value, dict):
        return None
    action = value.get('action')
    if action in ('menu', 'help', 'cart') and set(value) == {'action'}:
        return value
    if action == 'propose_add' and set(value) == {'action', 'product_id', 'quantity'}:
        return value if _valid_proposal(value['product_id'], value['quantity'], catalog) else None
    if action == 'answer' and set(value) in ({'action', 'text'}, {'action', 'text', 'product_id', 'quantity'}):
        text = value.get('text')
        if not isinstance(text, str):
            return None
        cleaned = text.strip()
        if not cleaned or len(cleaned) > 1200:
            return None
        if 'product_id' in value:
            if not _valid_proposal(value['product_id'], value['quantity'], catalog):
                return None
            return {'action': 'answer', 'text': cleaned,
                    'product_id': value['product_id'], 'quantity': value['quantity']}
        return {'action': 'answer', 'text': cleaned}
    return None
