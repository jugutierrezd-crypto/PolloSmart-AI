"""PolloSmart's localhost-only administrative application."""
import hashlib
import logging
import os
import sqlite3
import sys
from pathlib import Path
from time import monotonic

import streamlit as st

# Streamlit's console entry point adds the script directory, not the project root.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database.sqlite import configured_db_path, initialize
from dashboard.auth import verify_password

PAGES = ('Inicio', 'Pedidos', 'Productos', 'Estadísticas', 'Historial', 'Asistente IA')


def statistics_enabled():
    """The Statistics page is hidden unless POLLOSMART_SHOW_STATISTICS asks for it."""
    return os.environ.get('POLLOSMART_SHOW_STATISTICS', '').strip().casefold() in ('1', 'true', 'si', 'sí', 'on')


def visible_pages():
    return PAGES if statistics_enabled() else tuple(page for page in PAGES if page != 'Estadísticas')


def logout():
    st.session_state.clear()


def authenticated():
    verifier = os.environ.get('POLLOSMART_ADMIN_PASSWORD_HASH', '')
    session = st.session_state.get('admin_session')
    if not verifier:
        if session:
            logout()
        st.error('Configurá POLLOSMART_ADMIN_PASSWORD_HASH antes de iniciar sesión.')
        return False
    fingerprint = hashlib.sha256(verifier.encode()).digest()
    now = monotonic()
    if session and session[0] == fingerprint and now < session[1]:
        return True
    if session:
        logout()
    st.title('PolloSmart AI')
    st.caption('Acceso administrativo · Solo en este equipo')
    with st.form('login', clear_on_submit=True):
        password = st.text_input('Contraseña administrativa', type='password', max_chars=1024)
        if st.form_submit_button('Ingresar', type='primary'):
            if now < st.session_state.get('login_available_at', 0):
                st.error('Esperá unos segundos antes de volver a intentar.')
            elif verify_password(password, verifier):
                st.session_state.admin_session = (fingerprint, now + 3600)
                st.rerun()
            else:
                st.session_state.login_available_at = monotonic() + 1
                st.error('No se pudo iniciar sesión.')
    return False


def clear_order():
    st.session_state.pop('selected_order', None)
    st.session_state.pop('order_notice', None)


def main():
    st.set_page_config(page_title='PolloSmart AI · Administración', page_icon='🍗', layout='wide')
    if st.get_option('server.address') not in ('127.0.0.1', 'localhost', '::1'):
        st.error('PolloSmart solo admite acceso desde localhost.')
        st.stop()
    if not authenticated():
        return
    configured = os.environ.get('POLLOSMART_DB')
    if not configured or not Path(configured).expanduser().is_absolute():
        st.error('Configurá POLLOSMART_DB con la misma ruta absoluta que usa Telegram.')
        return
    path = configured_db_path()
    if not path.is_file():
        st.error('La base de datos configurada no existe. Revisá POLLOSMART_DB.')
        return
    try:
        initialize(path)
    except (sqlite3.Error, OSError, ValueError) as exc:
        logging.getLogger(__name__).warning('SQLite initialization failed: %s', type(exc).__name__)
        st.error('No se pudo abrir o actualizar SQLite. Revisá la configuración y los permisos.')
        return
    from dashboard.ui import alert_settings
    from dashboard.views.orders import preserve_order_filters, route_attention_target

    route_attention_target()
    with st.sidebar:
        st.subheader('🍗 PolloSmart AI')
        st.caption('Administración del restaurante')
        page = st.radio('Navegación principal', visible_pages(), key='navigation', on_change=clear_order)
        st.caption('Hora local: Bogotá · Moneda: COP')
        with st.expander('Cuenta y configuración'):
            alert_settings()
            st.button('Cerrar sesión', on_click=logout)
    preserve_order_filters(page)
    st.title('Tablero de turno' if page == 'Inicio' else page)
    try:
        render(path, page, st.session_state.admin_session[1])
    except sqlite3.Error as exc:
        logging.getLogger(__name__).warning('SQLite operation failed: %s', type(exc).__name__)
        st.error('No se pudo acceder a SQLite. Volvé a intentar.')


def render(path, page, expiry):
    if page == 'Asistente IA':
        from dashboard.views.assistant import assistant
        assistant(path)
    elif page == 'Inicio':
        from dashboard.views.home import home
        # Expenses are registered in Statistics; while it is hidden the form lives here.
        home(path, expiry=expiry, expense_entry=not statistics_enabled())
    elif page == 'Estadísticas':
        from dashboard.views.reports import reports
        reports(path, finance=True)
    elif page == 'Productos':
        from dashboard.views.products import products
        products(path)
    else:
        from dashboard.views.orders import orders
        from dashboard.views.reports import history_export
        orders(path, page, history_export(path) if page == 'Historial' else None, expiry=expiry)


if __name__ == '__main__':
    main()
