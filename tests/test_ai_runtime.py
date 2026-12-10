"""Limits that keep the local model from freezing the machine.

Everything is simulated: fake model, fake clock, fake memory reading. No Ollama and no network.
"""
import ast
import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from streamlit.testing.v1 import AppTest

from app.agents import runtime
from app.agents.admin import mining_assistant
from app.agents.admin.mining_assistant import AdminMiningAssistant
from app.agents.customer import agentic_rag
from app.agents.customer.agentic_rag import DEFAULT_PDF, KnowledgeBase, OllamaAgenticRAG
from app.agents.runtime import (BUSY, LOW_MEMORY, SLOW, AIUnavailable, Deadline, Limits, ai_slot, available_mb,
                                estimated_mb)
from app.database.sqlite import initialize
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot import main as bot_main
from app.telegram_bot.conversations import UNAVAILABLE, CustomerConversation
from app.telegram_bot.handlers import handle
from app.tools.customer_tools import CustomerTools
from test_agentic_rag import DeterministicEmbeddings

TODAY = date(2026, 5, 20)
OPEN_QUESTION = '¿Cómo va el negocio?'
SALES_QUESTION = '¿Cuánto vendimos esta semana?'


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'runtime.sqlite3'
    initialize(path)
    return path


@pytest.fixture
def orders(db):
    return CustomerOrders(Restaurant(db), 5000)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def forbidden(*_):
    raise AssertionError('the model was called')


def agent(db, **kwargs):
    kwargs.setdefault('limits', Limits())
    return AdminMiningAssistant(db, today=TODAY, **kwargs)


def executor(invoke):
    return lambda tools, _prompt: SimpleNamespace(invoke=lambda payload: invoke({t.name: t for t in tools}))


# --- Limits, memory, slot and deadline ------------------------------------------------------------------------

def test_default_limits_are_conservative(monkeypatch):
    monkeypatch.setattr(runtime.os, 'cpu_count', lambda: 4)
    for name in ('MAX_STEPS', 'MAX_TOKENS', 'CONTEXT', 'TIMEOUT', 'MIN_FREE_MB', 'THREADS'):
        monkeypatch.delenv(f'POLLOSMART_AI_{name}', raising=False)
    limits = Limits.from_env()
    assert (limits.max_steps, limits.max_tokens, limits.context, limits.timeout) == (3, 384, 4096, 60)
    assert Limits.from_env(timeout=35).timeout == 35
    assert limits.threads == 2 and Limits().threads == 2  # Two of the four CPUs stay free.


@pytest.mark.parametrize('name, value, field, expected', [
    ('MAX_STEPS', '2', 'max_steps', 2), ('MAX_STEPS', '50', 'max_steps', 3), ('MAX_STEPS', 'x', 'max_steps', 3),
    ('MAX_TOKENS', '128', 'max_tokens', 128), ('MAX_TOKENS', '999999', 'max_tokens', 1024),
    ('CONTEXT', '2048', 'context', 2048), ('CONTEXT', '1', 'context', 1024), ('TIMEOUT', '90', 'timeout', 90),
    ('TIMEOUT', '0', 'timeout', 5), ('THREADS', '3', 'threads', 3), ('THREADS', '0', 'threads', 0),
    ('MIN_FREE_MB', '700', 'min_free_mb', 700), ('MIN_FREE_MB', '', 'min_free_mb', None)])
def test_limits_come_from_the_environment_within_bounds(monkeypatch, name, value, field, expected):
    monkeypatch.setenv(f'POLLOSMART_AI_{name}', value)
    assert getattr(Limits.from_env(), field) == expected


@pytest.mark.parametrize('cpus, expected', [(1, 1), (2, 1), (4, 2), (8, 6), (None, 2)])
def test_the_model_never_takes_every_cpu_by_default(monkeypatch, cpus, expected):
    monkeypatch.setattr(runtime.os, 'cpu_count', lambda: cpus)
    assert runtime.default_threads() == expected


@pytest.mark.parametrize('threads, sent', [(2, 2), (0, None)])
def test_the_thread_limit_reaches_every_ollama_client(db, threads, sent):
    mining_assistant._chat_model.cache_clear()
    limits = Limits(threads=threads)
    provider = OllamaAgenticRAG(limits=limits)
    assert agent(db, limits=limits)._get_llm().num_thread == sent
    assert provider._get_llm().num_thread == sent
    assert provider.kb._get_embeddings().num_thread == sent


def test_required_memory_follows_the_model_size_unless_configured():
    assert estimated_mb('qwen2.5:7b') == 5700 and estimated_mb('qwen2.5:1.5b') == 1850
    assert estimated_mb('llama3.2:1b') == 1500 and estimated_mb('modelo-sin-tamano') == 2048
    assert Limits().required_mb('qwen2.5:7b') == 5700
    assert Limits(min_free_mb=100).required_mb('qwen2.5:7b') == 100


def test_available_memory_is_read_from_meminfo(tmp_path):
    meminfo = tmp_path / 'meminfo'
    meminfo.write_text('MemTotal:       8000000 kB\nMemAvailable:    2097152 kB\n')
    assert available_mb(str(meminfo)) == 2048
    assert available_mb(str(tmp_path / 'missing')) is None


def test_slot_rejects_low_memory_and_a_second_call_and_is_always_released():
    with pytest.raises(AIUnavailable) as error, ai_slot(1000, memory=lambda: 500):
        pass
    assert error.value.reason == 'memory'
    with ai_slot(1000, memory=lambda: None):  # Unreadable memory never blocks.
        with pytest.raises(AIUnavailable) as error, ai_slot(0):
            pass
        assert error.value.reason == 'busy'
    with pytest.raises(RuntimeError), ai_slot(0):
        raise RuntimeError('boom')
    with ai_slot(0):
        pass


def test_deadline_with_a_simulated_clock():
    clock = Clock()
    deadline = Deadline(30, clock=clock)
    clock.now = 30
    deadline.check()
    clock.now = 31
    with pytest.raises(AIUnavailable) as error:
        deadline.check()
    assert error.value.message == SLOW


# --- Admin assistant ------------------------------------------------------------------------------------------

def test_low_memory_answers_without_the_model(db):
    low = agent(db, executor_factory=forbidden, memory=lambda: 100)
    result = low.ask(OPEN_QUESTION)
    assert result['answer'].startswith(LOW_MEMORY) and result['trace'] == []
    assert 'No hay' in low.ask(SALES_QUESTION)['answer']  # Clear questions never needed the model.


def test_busy_assistant_says_so_instead_of_loading_a_second_call(db):
    assistant = agent(db, executor_factory=forbidden)
    with ai_slot(0):
        assert assistant.ask(OPEN_QUESTION)['answer'] == BUSY
        assert assistant.ask(SALES_QUESTION)['trace']


@pytest.mark.parametrize('error', [httpx.ReadTimeout('slow'), httpx.ConnectTimeout('slow'), TimeoutError()])
def test_a_timeout_gives_the_friendly_message(db, error):
    def fail(_tools):
        raise error

    assert agent(db, executor_factory=executor(fail)).ask(OPEN_QUESTION)['answer'] == SLOW


def test_a_timeout_after_reading_the_data_still_answers_from_it(db):
    def fail(tools):
        tools['resumen_negocio'].invoke({})
        raise httpx.ReadTimeout('slow')

    result = agent(db, executor_factory=executor(fail)).ask(OPEN_QUESTION)
    assert result['trace'][0]['tool'] == 'resumen_negocio' and result['footer']


def test_an_answer_that_arrives_after_the_deadline_is_dropped(db):
    clock = Clock()

    def slow(_tools):
        clock.now = 61
        return {'output': 'Podés preguntarme por las ventas del negocio.'}

    assert agent(db, executor_factory=executor(slow), clock=clock).ask(OPEN_QUESTION)['answer'] == SLOW


def test_running_out_of_steps_gives_the_friendly_message(db):
    stopped = executor(lambda _t: {'output': 'Agent stopped due to iteration limit or time limit.'})
    assert agent(db, executor_factory=stopped).ask(OPEN_QUESTION)['answer'] == SLOW


def test_other_errors_are_not_swallowed(db):
    def fail(_tools):
        raise ConnectionError('ollama down')

    with pytest.raises(ConnectionError):
        agent(db, executor_factory=executor(fail)).ask(OPEN_QUESTION)
    with ai_slot(0):  # The slot was released.
        pass


def test_long_text_without_any_data_is_not_shown(db):
    rambling = '¿Cuántas ventas hubo? ¿Cuál fue la utilidad? Analicemos el negocio. ' * 8
    result = agent(db, executor_factory=executor(lambda _t: {'output': rambling})).ask(OPEN_QUESTION)
    assert result['answer'] == mining_assistant.CLARITY['sin_consulta'] and result['trace'] == []


class FakeChat(BaseChatModel):
    """Chat model that asks for the same tool every time it is called."""

    tool: str = 'resumen_negocio'
    calls: list = []
    clock: object = None

    @property
    def _llm_type(self):
        return 'fake'

    def bind_tools(self, tools, **_kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **_kwargs):
        self.calls.append(1)
        if self.clock is not None:
            self.clock.now += 100
        message = AIMessage(content='', tool_calls=[{'name': self.tool, 'args': {}, 'id': str(len(self.calls))}])
        return ChatResult(generations=[ChatGeneration(message=message)])


def test_the_real_agent_calls_the_model_only_once_per_question(db):
    model = FakeChat(calls=[])
    result = agent(db, llm=model).ask(OPEN_QUESTION)
    assert len(model.calls) == 1 and result['trace'][0]['tool'] == 'resumen_negocio' and result['footer']


def test_the_real_agent_stops_after_three_steps(db):
    model = FakeChat(tool='no_existe', calls=[])
    result = agent(db, llm=model, max_iterations=10).ask(OPEN_QUESTION)
    assert len(model.calls) == 3 and result['answer'] == SLOW


def test_the_real_agent_is_cut_off_by_the_clock(db):
    clock = Clock()
    model = FakeChat(tool='no_existe', calls=[], clock=clock)
    result = agent(db, llm=model, clock=clock).ask(OPEN_QUESTION)
    assert len(model.calls) == 1 and result['answer'] == SLOW


# --- Lazy and cached initialisation ---------------------------------------------------------------------------

def test_the_model_client_is_built_once_with_the_limits(db, monkeypatch):
    mining_assistant._chat_model.cache_clear()
    monkeypatch.setenv('POLLOSMART_OLLAMA_MODEL', 'qwen2.5:1.5b')
    limits = Limits(context=2048, max_tokens=128, timeout=20)
    first, second = (agent(db, limits=limits)._get_llm() for _ in range(2))
    assert first is second and first.model == 'qwen2.5:1.5b'
    assert (first.num_ctx, first.num_predict, first.client_kwargs) == (2048, 128, {'timeout': 20})


def test_langchain_is_not_imported_until_the_model_is_needed():
    root = Path(__file__).resolve().parents[1] / 'app' / 'agents'
    for name in ('admin/mining_assistant', 'admin/presentation', 'admin/router', 'admin/statistics', 'runtime'):
        tree = ast.parse((root / f'{name}.py').read_text(encoding='utf-8'))
        top = [node.module if isinstance(node, ast.ImportFrom) else alias.name
               for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names]
        assert not [module for module in top if module and module.startswith('langchain')], name


def test_the_panel_builds_the_assistant_once(db, monkeypatch):
    import streamlit as st

    built = []

    class Fake:
        def __init__(self, path):
            built.append(path)

        def ask(self, question):
            return {'answer': f'ok {question}', 'trace': []}

    st.cache_resource.clear()
    monkeypatch.setattr(mining_assistant, 'AdminMiningAssistant', Fake)
    app = AppTest.from_string(f'''
from pathlib import Path
from dashboard.views.assistant import assistant
assistant(Path({str(db)!r}))
''', default_timeout=30).run()
    for question in ('uno', 'dos'):
        app = app.chat_input[0].set_value(question).run()
    assert not app.exception and len(built) == 1
    st.cache_resource.clear()


def test_building_the_bot_provider_loads_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv('POLLOSMART_CHROMA_DIR', str(tmp_path / 'chroma'))
    monkeypatch.setattr(KnowledgeBase, '_open', forbidden)
    provider = bot_main.build_rag_provider()
    assert not (tmp_path / 'chroma').exists() and provider.timeout == 35 and provider.max_iterations == 3
    assert provider.kb.timeout == 35


def test_the_index_is_opened_once_and_not_rebuilt_while_the_pdf_is_unchanged(tmp_path, monkeypatch):
    def knowledge():
        return KnowledgeBase(persist_dir=tmp_path / 'index', embeddings=DeterministicEmbeddings(),
                             collection_name='test_runtime')

    first = knowledge()
    store = first.ensure_ready()
    assert first.ensure_ready() is store
    monkeypatch.setattr(agentic_rag.Chroma, 'from_documents', forbidden)
    assert knowledge().search('horarios de atención', k=1)


def test_a_failed_index_build_can_be_retried_in_the_same_process(tmp_path):
    class SlowOnce(DeterministicEmbeddings):
        failed = False

        def embed_documents(self, texts):
            if not self.failed:
                self.failed = True
                raise httpx.ReadTimeout('slow')
            return super().embed_documents(texts)

    kb = KnowledgeBase(persist_dir=tmp_path / 'index', embeddings=SlowOnce(), collection_name='test_retry')
    with pytest.raises(httpx.ReadTimeout):
        kb.ensure_ready()
    assert not (kb.persist_dir / '.source.sha256').exists()
    assert '[Página ' in kb.search('horarios de atención', k=1)


def test_a_changed_document_replaces_the_index_without_duplicates(tmp_path):
    def knowledge():
        return KnowledgeBase(persist_dir=tmp_path / 'index', embeddings=DeterministicEmbeddings(),
                             collection_name='test_reindex')

    chunks = len(knowledge().ensure_ready().get()['ids'])
    (tmp_path / 'index' / '.source.sha256').write_text('otro documento')
    assert len(knowledge().ensure_ready().get()['ids']) == chunks


def test_indexing_has_a_longer_timeout_than_a_question():
    client = KnowledgeBase(timeout=35)._get_embeddings()
    assert client.client_kwargs == {'timeout': agentic_rag.INDEX_TIMEOUT}


def test_opening_hours_come_from_the_document_without_any_model():
    hours = KnowledgeBase(pdf_path=DEFAULT_PDF, embeddings=object()).section('Horarios de Atención')
    assert 'Lunes a jueves: 11:00 a 21:30' in hours and '(última toma de pedidos a las 21:45)' in hours
    assert 'Cobertura' not in hours


# --- Customer bot ---------------------------------------------------------------------------------------------

class Provider:
    supports_conversational = True

    def __init__(self, error=None, result=None):
        self.converse = AsyncMock(side_effect=error, return_value=result)
        self.interpret = AsyncMock(return_value=None)

    def opening_hours(self):
        return 'Lunes a jueves: 11:00 a 21:30.'


def say(bot, message, *, notify=None, sender=7):
    return asyncio.run(bot.respond(sender, {}, message=message, notify=notify))


@pytest.mark.parametrize('error, reason', [
    (TimeoutError(), 'timeout'), (httpx.ReadTimeout('slow'), 'timeout'),
    (AIUnavailable('busy', BUSY), 'busy'), (AIUnavailable('memory', LOW_MEMORY), 'memory')])
def test_the_bot_explains_and_does_not_ask_a_slow_model_twice(orders, error, reason):
    provider = Provider(error)
    reply = say(CustomerConversation(orders, provider=provider), '¿qué me recomendás para hoy?')
    assert reply.text == UNAVAILABLE[reason] and reply.buttons
    provider.interpret.assert_not_awaited()


def test_the_rules_keep_taking_orders_while_the_model_is_unavailable(orders):
    bot = CustomerConversation(orders, provider=Provider(AIUnavailable('memory', LOW_MEMORY)))
    say(bot, '2 pollos enteros')
    assert CustomerTools(orders, 7).cart()['items'][0]['quantity'] == 2


def test_a_slow_intent_provider_also_gets_the_friendly_message(orders):
    provider = SimpleNamespace(interpret=AsyncMock(side_effect=httpx.ReadTimeout('slow')))
    assert say(CustomerConversation(orders, provider=provider), 'contame del pollo del restaurante').text == SLOW


@pytest.mark.parametrize('question, expected', [
    ('¿Cuánto vale el pollo entero?', 'Pollo entero: 39.000 COP'), ('precio de las arepas', 'Porción de arepas'),
    ('Qué precio tiene la gaseosa personal?', 'Gaseosa personal'), ('mostrame la carta', 'Elegí una categoría'),
    ('¿Qué venden?', 'Elegí una categoría'), ('¿Qué horarios tienen?', '11:00 a 21:30'),
    ('¿A qué hora abren los sábados?', '11:00 a 21:30')])
def test_simple_exact_questions_skip_the_model(orders, question, expected):
    provider = Provider(AssertionError('the model was called'))
    notify = AsyncMock()
    reply = say(CustomerConversation(orders, provider=provider), question, notify=notify)
    assert expected in reply.text, reply.text
    provider.converse.assert_not_awaited()
    provider.interpret.assert_not_awaited()
    notify.assert_not_awaited()


def test_a_price_reply_offers_a_button_but_adds_nothing(orders):
    reply = say(CustomerConversation(orders, provider=Provider()), '¿Cuánto vale el pollo entero?')
    assert reply.buttons[0][1].startswith('add:') and CustomerTools(orders, 7).cart() is None


@pytest.mark.parametrize('question', ['¿Cuánto vale el domicilio?', '¿Qué horarios tienen en Palermo y puedo ir?',
                                      'cuánto es todo lo que pedí'])
def test_anything_else_still_goes_to_the_model(orders, question):
    provider = Provider(result={'text': 'Cubrimos el barrio Palermo.', 'add': [], 'remove': [], 'slots': {},
                                'proposal': None})
    say(CustomerConversation(orders, provider=provider), question)
    provider.converse.assert_awaited_once()


def test_without_ai_nothing_changes(orders):
    bot = CustomerConversation(orders)
    assert say(bot, '¿Cuánto vale el pollo entero?').text == bot.skill('seguridad')


def test_the_customer_is_told_before_a_model_call(orders):
    events = []
    provider = Provider()
    provider.converse = AsyncMock(side_effect=lambda **_: events.append('model'))
    notify = AsyncMock(side_effect=lambda: events.append('aviso'))
    say(CustomerConversation(orders, provider=provider), '¿qué me recomendás para hoy?', notify=notify)
    assert events[:2] == ['aviso', 'model']


def test_telegram_shows_the_processing_notice(orders):
    reply_text = AsyncMock()
    provider = Provider(TimeoutError())
    update = SimpleNamespace(callback_query=None, effective_chat=SimpleNamespace(type='private', id=7),
                             effective_user=SimpleNamespace(id=7, is_bot=False, first_name='Ana'),
                             effective_message=SimpleNamespace(text='¿qué me recomendás para hoy?',
                                                               reply_text=reply_text))
    context = SimpleNamespace(bot_data={'conversation': CustomerConversation(orders, provider=provider)}, user_data={})
    asyncio.run(handle(update, context))
    assert [call.args[0] for call in reply_text.await_args_list] == [runtime.PROCESSING, SLOW]


def test_the_provider_stops_before_the_model_when_memory_is_low(tmp_path):
    kb = SimpleNamespace(search=forbidden)
    provider = OllamaAgenticRAG(kb, executor_factory=forbidden, memory=lambda: 100)
    with pytest.raises(AIUnavailable) as error:
        asyncio.run(provider.converse(message='hola', instructions=(), catalog=[]))
    assert error.value.reason == 'memory'


def test_the_provider_drops_an_answer_that_arrives_late():
    clock = Clock()

    def slow(_tools, _prompt):
        def invoke(_payload):
            clock.now = 36
            return {'output': 'Atendemos desde las 11:00.'}
        return SimpleNamespace(invoke=invoke)

    provider = OllamaAgenticRAG(SimpleNamespace(search=lambda *_a, **_k: ''), executor_factory=slow, clock=clock,
                                limits=Limits(timeout=35))
    with pytest.raises(AIUnavailable):
        asyncio.run(provider.interpret(message='hola', instructions=(), catalog=[]))
    with ai_slot(0):
        pass
