"""Offline tests for the local Agentic RAG knowledge base and customer provider."""
import asyncio
import hashlib
import math
import re
from pathlib import Path

import pytest

from app.agents.customer.agentic_rag import DEFAULT_PDF, KnowledgeBase, OllamaAgenticRAG
from app.agents.customer.provider import validate_intent
from app.database.sqlite import initialize
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.tools.customer_tools import CustomerTools


class DeterministicEmbeddings:
    """Fast local bag-of-words hashed embeddings for offline ChromaDB tests."""

    dim = 64

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in re.findall(r'[a-z0-9áéíóúñ]+', text.casefold()):
            digest = hashlib.sha256(token.encode('utf-8')).digest()
            idx = digest[0] % self.dim
            vec[idx] += 1.0 if (digest[1] % 2 == 0) else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


@pytest.fixture
def kb(tmp_path):
    return KnowledgeBase(
        pdf_path=DEFAULT_PDF,
        persist_dir=tmp_path / 'chroma_test',
        embeddings=DeterministicEmbeddings(),
        collection_name='test_pollosmart_rag',
    )


@pytest.fixture
def env(tmp_path):
    db = tmp_path / 'bot.sqlite3'
    initialize(db)
    restaurant = Restaurant(db)
    orders = CustomerOrders(restaurant, delivery_fee=5000)
    return db, restaurant, orders


def test_knowledge_base_indexes_pdf_caches_and_retrieves(kb):
    result = kb.search('Palermo El Cable cobertura domicilio Manizales', k=4)
    assert '[Página ' in result
    assert 'Palermo' in result or 'domicilio' in result.casefold()
    stamp = kb.persist_dir / '.source.sha256'
    assert stamp.is_file()
    first_stamp = stamp.read_text(encoding='utf-8')
    # A second KnowledgeBase instance reuses the persisted Chroma index without error.
    reloaded = KnowledgeBase(
        pdf_path=DEFAULT_PDF,
        persist_dir=kb.persist_dir,
        embeddings=DeterministicEmbeddings(),
        collection_name='test_pollosmart_rag',
    )
    assert '[Página ' in reloaded.search('horarios de atención', k=2)
    assert stamp.read_text(encoding='utf-8') == first_stamp


def test_ollama_url_validation_rejects_remote_http():
    with pytest.raises(ValueError, match='Ollama'):
        OllamaAgenticRAG(base_url='http://example.com:11434')


def test_validate_intent_accepts_safe_answer_and_rejects_bad_payloads():
    catalog = [{'id': 1, 'name': 'Pollo entero', 'price': 39000}]
    assert validate_intent({'action': 'answer', 'text': '  Atendemos desde las 11:00.  '}, catalog) == {
        'action': 'answer', 'text': 'Atendemos desde las 11:00.'
    }
    assert validate_intent({'action': 'answer', 'text': 'Te recomiendo el pollo entero.', 'product_id': 1, 'quantity': 2},
                           catalog) == {
        'action': 'answer', 'text': 'Te recomiendo el pollo entero.', 'product_id': 1, 'quantity': 2
    }
    assert validate_intent({'action': 'answer', 'text': '   '}, catalog) is None
    assert validate_intent({'action': 'answer', 'text': 'x' * 1201}, catalog) is None
    assert validate_intent({'action': 'answer', 'text': 'ok', 'product_id': 99, 'quantity': 1}, catalog) is None
    assert validate_intent({'action': 'answer', 'text': 'ok', 'product_id': 1, 'quantity': 0}, catalog) is None
    assert validate_intent({'action': 'confirm_order', 'order_id': 1}, catalog) is None


def test_agentic_rag_tools_query_chroma_live_catalog_and_propose_without_mutating(kb, env):
    db, _, orders = env
    # Mark 'Porción de arroz' sold out and update price of 'Pollo entero' to verify LIVE SQLite catalog is used.
    products = orders.products()
    whole = next(p for p in products if p['name'] == 'Pollo entero')
    rice = next(p for p in products if p['name'] == 'Porción de arroz')
    Catalog(db).update_product(whole['id'], price=41500)
    Catalog(db).update_product(rice['id'], available=False)

    captured = {}

    class FakeExecutor:
        def __init__(self, tools):
            self.by_name = {t.name: t for t in tools}

        def invoke(self, payload):
            captured['policy'] = self.by_name['buscar_politicas'].invoke({'consulta': 'horarios Palermo'})
            captured['live'] = self.by_name['consultar_carta_viva'].invoke({'filtro': ''})
            captured['bad_prop'] = self.by_name['proponer_producto'].invoke({'product_id': rice['id'], 'quantity': 1})
            captured['good_prop'] = self.by_name['proponer_producto'].invoke({'product_id': whole['id'], 'quantity': 2})
            return {'output': 'Atendemos en Palermo. Te recomiendo 2 Pollos enteros (41.500 COP c/u).'}

    rag = OllamaAgenticRAG(kb, executor_factory=lambda tools, _prompt: FakeExecutor(tools))
    chatbot = CustomerConversation(orders, provider=rag)
    state = {}

    reply = asyncio.run(chatbot.respond(500, state, message='¿Entregan en Palermo y qué me recomendás para 6 personas?'))
    assert '41.500 COP' in captured['live']
    assert 'Porción de arroz' not in captured['live']
    assert 'inválido o agotado' in captured['bad_prop']
    assert 'Propuesta registrada' in captured['good_prop']
    assert 'Palermo' in reply.text
    assert any(cb == f"add:{whole['id']}:2" for _, cb in reply.buttons)
    # Cart must still be empty until the user clicks the deterministic button.
    assert CustomerTools(orders, 500).cart() is None
    # Clicking the button adds the item at the live SQLite price (2 * 41500 + 5000 = 88.000).
    added = asyncio.run(chatbot.respond(500, state, callback=f"add:{whole['id']}:2"))
    assert '88.000 COP' in added.text


def test_agentic_rag_out_of_scope_falls_back_to_security_skill(kb, env):
    _, _, orders = env

    class OutOfScopeExecutor:
        def invoke(self, _payload):
            return {'output': 'OUT_OF_SCOPE'}

    rag = OllamaAgenticRAG(kb, executor_factory=lambda _tools, _prompt: OutOfScopeExecutor())
    chatbot = CustomerConversation(orders, provider=rag)
    reply = asyncio.run(chatbot.respond(501, {}, message='¿Cuál es la capital de Francia?'))
    assert reply.text.startswith('Solo puedo ayudarte')
