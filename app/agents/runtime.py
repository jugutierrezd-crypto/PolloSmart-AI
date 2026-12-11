"""Keep a local model from freezing a small machine: limits, memory check, one call at a time, deadline.

Shared by the bot and the panel. No new dependencies: memory comes from /proc/meminfo. The slot is per
process, so the bot and the panel do not see each other's calls.
"""
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

SLOW = 'Estoy tardando más de lo normal, probá de nuevo o con una pregunta más corta.'
BUSY = 'Todavía estoy procesando otra consulta. Esperá un momento y volvé a preguntar.'
LOW_MEMORY = 'Hay poca memoria libre en el equipo, así que por ahora respondo sin IA.'
PROCESSING = '⏳ Estoy procesando tu consulta…'
MEMINFO = '/proc/meminfo'
_SLOT = threading.Lock()


class AIUnavailable(Exception):
    """The model was not called, or its answer was abandoned; `message` is safe to show."""

    def __init__(self, reason: str, message: str):
        super().__init__(reason)
        self.reason, self.message = reason, message


def _number(name, default, low, high):
    try:
        return max(low, min(int(os.getenv(name, '').strip()), high))
    except ValueError:
        return default


def default_threads() -> int:
    """CPUs for the model, leaving two to the system so the machine does not stall."""
    return max(1, (os.cpu_count() or 4) - 2)


def estimated_mb(model: str) -> int:
    """Free memory a local model needs to load: about 0.7 GB per billion parameters plus 0.8 GB."""
    match = re.search(r'(?<![\d.])(\d+(?:\.\d+)?)b(?![a-z])', (model or '').casefold())
    return int(float(match[1]) * 700 + 800) if match else 2048


@dataclass(frozen=True)
class Limits:
    max_steps: int = 3
    max_tokens: int = 384
    context: int = 4096
    timeout: float = 60.0
    min_free_mb: int | None = None  # None: estimated from the model name.
    threads: int = field(default_factory=default_threads)  # 0: Ollama decides (it uses every CPU).

    @classmethod
    def from_env(cls, *, timeout: int = 60) -> 'Limits':
        minimum = _number('POLLOSMART_AI_MIN_FREE_MB', -1, 0, 1_000_000)
        return cls(max_steps=_number('POLLOSMART_AI_MAX_STEPS', 3, 1, 3),
                   max_tokens=_number('POLLOSMART_AI_MAX_TOKENS', 384, 64, 1024),
                   context=_number('POLLOSMART_AI_CONTEXT', 4096, 1024, 8192),
                   timeout=float(_number('POLLOSMART_AI_TIMEOUT', timeout, 5, 600)),
                   min_free_mb=None if minimum < 0 else minimum,
                   threads=_number('POLLOSMART_AI_THREADS', default_threads(), 0, 64))

    def required_mb(self, model: str) -> int:
        return estimated_mb(model) if self.min_free_mb is None else self.min_free_mb


def available_mb(path: str = MEMINFO) -> int | None:
    """MemAvailable in MB, or None where it cannot be read (then nothing is blocked)."""
    try:
        with open(path, encoding='ascii') as source:
            for line in source:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


@contextmanager
def ai_slot(required_mb: int = 0, *, memory=available_mb):
    """Hold the only model slot of this process; raise instead of waiting or risking the machine."""
    free = memory() if memory and required_mb else None
    if free is not None and free < required_mb:
        raise AIUnavailable('memory', LOW_MEMORY)
    if not _SLOT.acquire(blocking=False):
        raise AIUnavailable('busy', BUSY)
    try:
        yield
    finally:
        _SLOT.release()


class Deadline:
    def __init__(self, seconds: float, *, clock=time.monotonic):
        self._clock = clock
        self._end = clock() + seconds

    def check(self) -> None:
        if self._clock() > self._end:
            raise AIUnavailable('timeout', SLOW)


def deadline_callbacks(deadline: Deadline) -> list:
    """LangChain callback that stops generating once the deadline passes (closing the stream stops Ollama)."""
    from langchain_core.callbacks import BaseCallbackHandler

    class Guard(BaseCallbackHandler):
        raise_error = True  # Otherwise LangChain only logs what a callback raises.

        def on_chat_model_start(self, *_args, **_kwargs):
            deadline.check()

        def on_llm_new_token(self, *_args, **_kwargs):
            deadline.check()

        def on_tool_start(self, *_args, **_kwargs):
            deadline.check()

    return [Guard()]


def is_timeout(error: BaseException) -> bool:
    return isinstance(error, TimeoutError) or 'Timeout' in type(error).__name__
