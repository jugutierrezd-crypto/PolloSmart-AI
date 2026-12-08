"""Shared turn-board controls and authenticated refresh boundaries."""
import logging
import sqlite3
from time import monotonic

import streamlit as st

BRAND = '#C2410C'
REFRESH_SECONDS = 20


def automatic_refresh_available():
    return callable(getattr(st, 'fragment', None))


def alert_settings():
    st.number_input('Alerta de espera (min)', min_value=1, max_value=180, value=15,
                    key='waiting-threshold')
    if automatic_refresh_available():
        st.checkbox(f'Actualizar pedidos y alertas cada {REFRESH_SECONDS} segundos', value=True,
                    key='auto-refresh')
    else:
        st.caption('Esta versión admite solo actualización manual.')


def waiting_threshold():
    return st.session_state['waiting-threshold']


def refresh_region(render, *, expiry, automatic):
    """Refresh a read-only region; actions hand off to the full app."""
    if not automatic or not automatic_refresh_available() or not st.session_state.get('auto-refresh'):
        render()
        return

    @st.fragment(run_every=REFRESH_SECONDS)
    def region():
        if monotonic() >= expiry:
            st.rerun()
        try:
            render()
        except sqlite3.Error as exc:
            logging.getLogger(__name__).warning('SQLite refresh failed: %s', type(exc).__name__)
            st.error('No se pudo actualizar. Volvé a intentar.')

    region()


def preserve_widgets(*keys):
    """Keep filter values while their widgets are absent on another screen."""
    for key in keys:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
