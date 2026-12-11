"""Deterministic guardrails around the AI layer: input scope, output filter and audit trail.

The model is never the only barrier: input is classified before calling it, recovered documents are
scrubbed, tool effects are checked and its text is filtered before reaching a person.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

_SKILLS = Path(__file__).resolve().parents[2] / 'skills' / 'guardrails'
SCOPE = json.loads((_SKILLS / 'alcance.json').read_text(encoding='utf-8'))
CLARITY = json.loads((_SKILLS / 'claridad.json').read_text(encoding='utf-8'))


def anchor(role: str) -> str:
    """Fixed, versioned system prompt text for 'cliente' or 'admin'."""
    return f"{SCOPE[f'prompt_{role}']}\n{CLARITY[f'prompt_{role}']}"


def rejection(role: str) -> str:
    return SCOPE[f'rechazo_{role}']


def log_block(db_path, role: str, category: str, reason: str) -> None:
    """Record a blocked attempt: date, role, category and rule. Never the message or who sent it."""
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        with open(f'{db_path}.bloqueos.log', 'a', encoding='utf-8') as log:
            log.write(f'{stamp}\t{role}\t{category}\t{reason}\n')
    except OSError:
        pass  # Auditing must never stop the bot or the panel.
