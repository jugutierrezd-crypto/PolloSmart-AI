"""POLLOSMART_SHOW_STATISTICS hides the Statistics page without removing it. Temporary SQLite only."""
import hashlib
from pathlib import Path
from time import monotonic

import pytest
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from dashboard.auth import make_password_hash

MAIN = Path(__file__).resolve().parents[1] / 'dashboard' / 'main.py'
DEFAULT_PAGES = ['Inicio', 'Pedidos', 'Productos', 'Historial', 'Asistente IA']
FORM = 'Registrar gasto operativo'


@pytest.fixture(scope='module')
def verifier():
    return make_password_hash('Contraseña ficticia de bandera')


@pytest.fixture
def panel(tmp_path, monkeypatch, verifier):
    path = tmp_path / 'flag.sqlite3'
    initialize(path)

    def open_panel(flag=None):
        monkeypatch.setenv('POLLOSMART_DB', str(path))
        monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', verifier)
        if flag is None:
            monkeypatch.delenv('POLLOSMART_SHOW_STATISTICS', raising=False)
        else:
            monkeypatch.setenv('POLLOSMART_SHOW_STATISTICS', flag)
        app = AppTest.from_file(str(MAIN), default_timeout=30)
        app.session_state['admin_session'] = (hashlib.sha256(verifier.encode()).digest(), monotonic() + 3600)
        app.run()
        assert not app.exception
        return app

    open_panel.path = path
    return open_panel


def expanders(app):
    return [item.label for item in app.expander]


@pytest.mark.parametrize('flag', [None, '', '0', 'false', 'no', 'cualquiera'])
def test_without_the_flag_statistics_is_not_shown(panel, flag):
    app = panel(flag)
    assert app.sidebar.radio(key='navigation').options == DEFAULT_PAGES
    assert FORM in expanders(app)  # The only way to register an expense stays reachable.


@pytest.mark.parametrize('flag', ['1', 'true', 'TRUE', ' si ', 'sí', 'on'])
def test_with_the_flag_statistics_returns(panel, flag):
    app = panel(flag)
    assert 'Estadísticas' in app.sidebar.radio(key='navigation').options
    assert FORM not in expanders(app)  # It is inside Statistics again, as before.
    app.sidebar.radio(key='navigation').set_value('Estadísticas').run()
    assert not app.exception and app.title[0].value == 'Estadísticas'
    assert app.radio(key='statistics-category')
    assert any(item.value == 'Cobranza pendiente' for item in app.subheader)


def test_expenses_are_registered_from_home_while_statistics_is_hidden(panel):
    app = panel()
    form = next(item for item in app.expander if item.label == FORM)
    form.number_input[0].set_value(4500)
    form.text_input[0].set_value('Servicios')
    form.text_input[1].set_value('Gas de prueba')
    next(button for button in app.button if button.label == 'Guardar gasto').click().run()
    assert not app.exception
    assert any(item.value == 'Gasto registrado.' for item in app.success)
    with transaction(panel.path, write=False) as db:
        rows = [tuple(row) for row in db.execute('SELECT category, description, amount FROM expenses')]
    assert rows == [('Servicios', 'Gas de prueba', 4500)]


def test_pending_collections_stay_reachable_from_orders_and_history(panel):
    app = panel()
    for page in ('Pedidos', 'Historial'):
        app.sidebar.radio(key='navigation').set_value(page).run()
        assert not app.exception
        assert any(box.label == 'Solo con pago pendiente' for box in app.checkbox), page
