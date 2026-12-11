"""Last barrier: filter model text and recovered documents, and check what a tool call may change."""
import difflib
import re

from app.agents.guardrails import SCOPE, CLARITY
from app.agents.guardrails.scope import (_FINANCE, _OFF_TASK, _OFF_TOPIC, has_business_signal, injection_reason,
                                         normalize)

_SECRETS = re.compile(
    r'\b\d{8,10}:[A-Za-z0-9_-]{30,}|\bsk-[A-Za-z0-9_-]{16,}|\b(?:scrypt|pbkdf2)[:$_]\S{16,}|'
    r'\b(?:TELEGRAM_BOT_TOKEN|POLLOSMART_[A-Z_]{3,})\b|(?i:api[_ -]?key\s*[:=])')
# Colombian mobiles and landlines, and e-mails. Money («$1.250.000», «41.500 COP») does not match.
_CONTACT = re.compile(
    r'(?<![\d$.,])(?:\+?57[ -]?)?(?:3\d{2}|60\d)[ -]?\d{3}[ -]?\d{4}(?![\d.,]| ?COP)|[\w.+-]+@[\w-]+\.[\w.]+')
_INTERNAL = ('reglas estrictas', 'out_of_scope', 'ancla de alcance', 'ancla de claridad', 'carta viva de sqlite',
             'fragmentos recuperados', 'system prompt')
_COURTESY = frozenset('hola gracias listo claro dale perfecto anotado entendido bienvenido bienvenida provecho '
                      'gusto agregado ok bueno genial'.split())


def _shingles(text, size=8):
    words = re.findall(r'[a-z0-9]+', normalize(text))
    return {' '.join(words[i:i + size]) for i in range(len(words) - size + 1)}


_ANCHORS = tuple(v for skill in (SCOPE, CLARITY) for k, v in skill.items() if k.startswith('prompt_'))


def leaks_prompt(text: str, prompts=()) -> bool:
    norm = normalize(text)
    if any(marker in norm for marker in _INTERNAL):
        return True
    found = _shingles(text)
    return bool(found) and any(found & _shingles(prompt) for prompt in (*_ANCHORS, *prompts))


def blocked_reason(text: str, role: str = 'cliente', *, allowed_text: str = '', vocabulary=(), prompts=()) -> str:
    """Why a model answer must not be shown, or '' if it is safe."""
    if _SECRETS.search(text):
        return 'claves'
    if leaks_prompt(text, prompts):
        return 'instrucciones_internas'
    known = re.sub(r'\D', '', allowed_text)
    for contact in _CONTACT.findall(text):
        digits = re.sub(r'\D', '', contact)[-10:]
        if (contact.casefold() not in allowed_text.casefold()) if '@' in contact else digits not in known:
            return 'datos_personales'
    if '```' in text or injection_reason(text):
        return 'codigo_o_manipulacion'
    norm = normalize(text)
    if role == 'cliente' and _FINANCE.search(norm):
        return 'finanzas_del_negocio'
    if _OFF_TASK.search(norm):
        return 'tarea_ajena'
    business = has_business_signal(text, role, vocabulary) or re.search(r'\$ ?\d|\bcop\b|\b\d{1,2}:\d{2}\b', norm)
    if business:
        return ''
    words = re.findall(r'[a-z]+', norm)
    if len(words) <= 8 and _COURTESY & set(words) and not _OFF_TOPIC.search(norm):
        return ''
    return 'tema_ajeno'


def scrub(text: str) -> str:
    """Drop sentences of a recovered document that try to give the model orders."""
    parts = re.split(r'(?<=[.!?\n])', text)
    return ''.join(part for part in parts if not injection_reason(part))


_GENERIC = frozenset({'porcion', 'personal', 'familiar', 'con', 'del', 'las', 'los'})
_REMOVAL = re.compile(r'\b(?:quit|sac|elimin|borr|sin|no quiero|ya no|cambi|mejor|solo|dejal?|menos)\w*')


def _singular(word):
    return word[:-1] if len(word) > 3 and word.endswith('s') else word


def mentions_product(message: str, name: str) -> bool:
    """The customer's own words name this product (typos tolerated)."""
    said = {_singular(w) for w in re.findall(r'[a-z0-9]+', normalize(message))}
    wanted = {_singular(w) for w in re.findall(r'[a-z0-9]+', normalize(name))
              if len(w) >= 3 and w not in _GENERIC}
    return any(difflib.get_close_matches(word, said, n=1, cutoff=0.75) for word in wanted)


def asks_removal(message: str) -> bool:
    return bool(_REMOVAL.search(normalize(message)))
