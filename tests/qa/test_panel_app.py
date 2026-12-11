"""QA del panel con Streamlit AppTest: inicio de sesión y carga de cada vista (12 pruebas)."""
import pytest

pytestmark = pytest.mark.qa
# Estadísticas is hidden by default (POLLOSMART_SHOW_STATISTICS); see tests/test_statistics_flag.py.
PAGES = ['Inicio', 'Pedidos', 'Productos', 'Historial', 'Asistente IA']


# --- Inicio de sesión y bloqueo sin sesión (6) ---

def test_without_configured_hash_nothing_is_shown(panel):
    app = panel(signed_in=False, verifier='')
    assert 'Configurá POLLOSMART_ADMIN_PASSWORD_HASH' in app.error[0].value
    assert not app.sidebar.radio and not app.text_input


def test_wrong_password_is_rejected(panel):
    app = panel(signed_in=False)
    app.text_input[0].set_value('contraseña equivocada')
    app.button[0].click().run()
    assert app.error[0].value == 'No se pudo iniciar sesión.' and not app.sidebar.radio


def test_correct_password_opens_navigation(panel, password):
    app = panel(signed_in=False)
    app.text_input[0].set_value(password)
    app.button[0].click().run()
    assert not app.exception and app.sidebar.radio[0].options == PAGES


def test_expired_session_asks_for_password_again(panel):
    app = panel(expires_in=-1)
    assert not app.sidebar.radio and app.text_input[0].label == 'Contraseña administrativa'


def test_session_from_other_hash_is_not_accepted(panel):
    from dashboard.auth import make_password_hash
    app = panel(verifier=make_password_hash('Otra contraseña ficticia larga'))
    assert not app.sidebar.radio and app.text_input


def test_missing_database_is_reported_after_login(panel, tmp_path):
    app = panel(db=tmp_path / 'no-existe.sqlite3')
    assert app.error[0].value == 'La base de datos configurada no existe. Revisá POLLOSMART_DB.'


# --- Cada vista carga sin excepciones, con la base vacía (6) ---

@pytest.mark.parametrize('page', PAGES)
def test_each_view_loads_on_empty_database(panel, page):
    app = panel(page)
    assert not app.exception, page
    assert app.title[0].value == ('Tablero de turno' if page == 'Inicio' else page)
