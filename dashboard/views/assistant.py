"""Conversational AI data-mining assistant view for the PolloSmart admin dashboard."""
import os
from pathlib import Path

import streamlit as st

SAMPLE_QUESTIONS = (
    '¿Cuántos pedidos y ventas se esperan el siguiente mes según los registros?',
    '¿Qué perfiles de clientes tenemos según PCA y K-Means y cuál genera más ingresos?',
    '¿Qué productos se compran juntos con más frecuencia y hubo días atípicos?',
    '¿Cómo evolucionaron los pedidos y ventas mes a mes?',
)

TOOL_LABELS = {
    'predecir_demanda': 'Pronóstico de demanda (Ridge · validación temporal)',
    'segmentar_clientes': 'Segmentación de clientes (StandardScaler + PCA + K-Means)',
    'patrones_de_compra': 'Patrones de compra y anomalías (Market Basket + z-score)',
    'resumen_mensual': 'Evolución mensual (SQLite)',
    'resumen_negocio': 'KPIs exactos del negocio (Analytics)',
    'cobranza': 'Cobranza pendiente (Analytics)',
    'productos': 'Productos, categorías y demanda (Analytics)',
    'ventas_por_dia': 'Ventas y pagos por día (Analytics)',
    'comparar_periodos': 'Comparación con el período anterior (Analytics)',
}


@st.cache_resource(show_spinner=False, max_entries=4)
def _assistant(path: str, model: str, base_url: str):
    """Built once per database and model; the model client is created on the first question that needs it."""
    from app.agents.admin.mining_assistant import AdminMiningAssistant

    return AdminMiningAssistant(path)


def _default_runner(path: Path, question: str) -> dict:
    return _assistant(str(path), os.getenv('POLLOSMART_OLLAMA_MODEL', ''),
                      os.getenv('POLLOSMART_OLLAMA_URL', '')).ask(question)


def _render_answer(entry: dict, key: str) -> None:
    """Fixed order: direct answer, chart or big number, short detail, then period/unit/source/limit."""
    st.markdown(_plain(entry['content']))
    spec = entry.get('chart')
    if spec and spec['kind'] == 'card':
        from app.agents.admin.presentation import formatted

        st.metric(spec['title'], formatted(spec['values'][0], spec['unit']))
    elif spec:
        from app.agents.admin.presentation import build_figure

        st.plotly_chart(build_figure(spec), key=key,
                        config={'displayModeBar': False, 'locale': 'es', 'responsive': True})
    if entry.get('detail'):
        st.markdown(_plain(entry['detail']))
    if entry.get('footer'):
        st.caption(_plain(entry['footer']))


def _plain(text: str) -> str:
    return text.replace('$', '\\$')  # Two peso amounts must not turn into a LaTeX formula.


def _render_trace(trace: list[dict]) -> None:
    if not trace:
        return
    names = ', '.join(TOOL_LABELS.get(item['tool'], item['tool']) for item in trace)
    with st.expander(f'Evidencia consultada ({len(trace)}): {names}', expanded=False):
        for item in trace:
            label = TOOL_LABELS.get(item['tool'], item['tool'])
            st.caption(f'**{label}**')
            st.json(item['data'])


def assistant(path: Path, *, runner=None) -> None:
    """Render the admin conversational data-mining chat over the active SQLite database."""
    model = os.getenv('POLLOSMART_OLLAMA_MODEL', 'qwen2.5:7b')
    st.caption(f'Asistente local de minería de datos · Modelo Ollama: `{model}` · Solo lectura y sin datos personales')

    messages = st.session_state.setdefault('assistant_messages', [])

    if messages:
        if st.button('Limpiar conversación', key='assistant-clear'):
            st.session_state['assistant_messages'] = []
            st.rerun()
    else:
        st.markdown('**Consultas rápidas de minería de datos**')
        cols = st.columns(2)
        for idx, sample in enumerate(SAMPLE_QUESTIONS):
            if cols[idx % 2].button(sample, key=f'sample-q-{idx}', use_container_width=True):
                st.session_state['assistant_pending'] = sample
                st.rerun()

    for index, entry in enumerate(messages):
        with st.chat_message(entry['role']):
            if entry['role'] == 'assistant':
                _render_answer(entry, f'assistant-chart-{index}')
                _render_trace(entry.get('trace', []))
            else:
                st.markdown(entry['content'])

    typed = st.chat_input('Preguntale a PolloSmart sobre pronósticos, segmentos, ventas o patrones...')
    question = typed or st.session_state.pop('assistant_pending', None)
    if not question:
        return

    messages.append({'role': 'user', 'content': question})
    with st.chat_message('user'):
        st.markdown(question)

    execute = runner or _default_runner
    with st.chat_message('assistant'):
        with st.spinner('Estoy procesando tu consulta…'):
            try:
                response = execute(path, question)
            except Exception:
                response = {
                    'answer': (
                        f'No pude conectar con Ollama (`{model}`). Verificá que `ollama serve` esté '
                        f'corriendo en tu equipo y que el modelo `{model}` esté descargado.'
                    ),
                    'trace': [],
                }
        entry = {'role': 'assistant', 'content': response.get('answer', ''), 'trace': response.get('trace', []),
                 **{key: response[key] for key in ('chart', 'detail', 'footer') if response.get(key)}}
        _render_answer(entry, f'assistant-chart-{len(messages)}')
        _render_trace(entry['trace'])

    messages.append(entry)
