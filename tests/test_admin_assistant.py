"""Offline tests for the admin data-mining AI assistant and its Streamlit view."""
import json
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from app.agents.admin.mining_assistant import OUT_OF_SCOPE_REPLY, AdminMiningAssistant
from scripts.seed_demo import seed

END = date(2026, 11, 30)


@pytest.fixture(scope='module')
def demo_db(tmp_path_factory):
    path = tmp_path_factory.mktemp('admin_ai') / 'admin_ml.sqlite3'
    seed(path, days=90, end=END, weekday_orders=6, weekend_orders=10, customers=36,
         profile='realistic', seed_value=2026)
    return path


def test_admin_assistant_rejects_remote_http_ollama_url(demo_db):
    with pytest.raises(ValueError, match='Ollama'):
        AdminMiningAssistant(demo_db, base_url='http://example.com:11434')


def test_admin_assistant_all_five_tools_and_trace_exclude_pii(demo_db):
    captured = {}

    class FakeExecutor:
        def __init__(self, tools):
            self.by_name = {t.name: t for t in tools}

        def invoke(self, _payload):
            captured['forecast'] = json.loads(self.by_name['predecir_demanda'].invoke({'dias_horizonte': 30}))
            captured['segments'] = json.loads(self.by_name['segmentar_clientes'].invoke({'k': 0}))
            captured['patterns'] = json.loads(self.by_name['patrones_de_compra'].invoke({'top_n': 4}))
            captured['monthly'] = json.loads(self.by_name['resumen_mensual'].invoke({}))
            captured['business'] = json.loads(self.by_name['resumen_negocio'].invoke({'fecha_inicio': '', 'fecha_fin': ''}))
            return {'output': f"Se esperan {captured['forecast']['predicted_orders']} pedidos el próximo mes."}

    agent = AdminMiningAssistant(demo_db, direct=False,  # The model path, with a simulated model.
                                 executor_factory=lambda tools, _prompt: FakeExecutor(tools))
    res = agent.ask('¿Cuántos pedidos se esperan el próximo mes?')
    assert res['in_scope'] is True
    assert str(captured['forecast']['predicted_orders']) in res['answer']
    assert len(res['trace']) == 5
    assert captured['forecast']['status'] == 'ok'
    assert captured['segments']['status'] == 'ok' and captured['segments']['silhouette_score'] > 0.3
    assert captured['patterns']['status'] == 'ok' and len(captured['patterns']['top_associations']) >= 1
    assert captured['monthly']['status'] == 'ok' and captured['monthly']['total_months'] >= 3
    assert captured['business']['completed_orders'] > 0
    # Ensure zero customer names/phones leaked anywhere in tool traces.
    serialized = json.dumps(res['trace'], ensure_ascii=False)
    assert 'FICTICIO Cliente' not in serialized
    assert '0000000' not in serialized


def test_admin_assistant_guardrails_out_of_scope_leaked_tool_and_input_limits(demo_db):
    class OutExecutor:
        def invoke(self, _payload):
            return {'output': 'OUT_OF_SCOPE'}

    out_agent = AdminMiningAssistant(demo_db, direct=False, executor_factory=lambda _t, _p: OutExecutor())
    res = out_agent.ask('¿Cuál es la capital de Japón?')
    assert res['in_scope'] is False and res['answer'] == OUT_OF_SCOPE_REPLY and res['trace'] == []

    class LeakExecutor:
        def invoke(self, _payload):
            return {'output': 'predecir_demanda {"dias_horizonte": 30}'}

    leak_agent = AdminMiningAssistant(demo_db, direct=False, executor_factory=lambda _t, _p: LeakExecutor())
    leaked = leak_agent.ask('¿Cuántos pedidos vienen?')
    assert 'predecir_demanda' not in leaked['answer']

    assert 'Escribí una pregunta' in out_agent.ask('   ')['answer']
    assert 'demasiado larga' in out_agent.ask('a' * 601)['answer']


def test_streamlit_assistant_view_chat_and_error_handling(demo_db):
    script = f'''
from pathlib import Path
from dashboard.views.assistant import assistant

def fake_runner(path, question):
    if 'error' in question:
        raise ConnectionError('ollama down')
    return {{
        'answer': 'Se proyectan 617 pedidos para el próximo mes (MAE 2.37).',
        'trace': [{{'tool': 'predecir_demanda', 'args': {{'dias_horizonte': 30}}, 'data': {{'predicted_orders': 617}}}}],
    }}

assistant(Path({str(demo_db)!r}), runner=fake_runner)
'''
    app = AppTest.from_string(script, default_timeout=20).run()
    assert not app.exception
    assert app.chat_input and not app.chat_input[0].disabled
    assert len(app.button) == 4  # Quick sample question buttons.

    app.chat_input[0].set_value('¿Cuántos pedidos se esperan el próximo mes?').run()
    assert not app.exception
    assert any('617 pedidos' in msg.markdown[0].value for msg in app.chat_message)

    app.chat_input[0].set_value('probar error de conexión').run()
    assert not app.exception
    assert any('No pude conectar con Ollama' in msg.markdown[0].value for msg in app.chat_message)

    app.button(key='assistant-clear').click().run()
    assert not app.exception
    assert len(app.chat_message) == 0
