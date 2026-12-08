"""Public dashboard and shared SQLite boundary checks on synthetic data."""
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app.database.sqlite import initialize, transaction
from app.services.restaurant import Restaurant
from dashboard import main as dashboard
from dashboard.auth import make_password_hash

PASSWORD = 'Contraseña sintética de prueba'
NEW_PASSWORD = 'Otra contraseña sintética de prueba'
ADDRESS = 'Dirección sintética de prueba'
SETUP = 'Configurá POLLOSMART_ADMIN_PASSWORD_HASH antes de iniciar sesión.'
COOLDOWN = 'Esperá unos segundos antes de volver a intentar.'
ABSOLUTE = 'Configurá POLLOSMART_DB con la misma ruta absoluta que usa Telegram.'
MISSING = 'La base de datos configurada no existe. Revisá POLLOSMART_DB.'
UNREADABLE = 'No se pudo abrir o actualizar SQLite. Revisá la configuración y los permisos.'


def dashboard_entrypoint():
    from dashboard.main import main

    main()


@pytest.fixture
def app_factory(monkeypatch, tmp_path):
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(PASSWORD))
    monkeypatch.setenv('POLLOSMART_DB', str(tmp_path / 'unused.sqlite3'))
    monkeypatch.chdir(tmp_path)
    get_option = st.get_option
    monkeypatch.setattr(st, 'get_option', lambda key: '127.0.0.1' if key == 'server.address' else get_option(key))
    monkeypatch.delattr(st, 'fragment', raising=False)
    return lambda: AppTest.from_function(dashboard_entrypoint, default_timeout=15).run()


@pytest.fixture
def db_access(monkeypatch, tmp_path):
    """Observe connections and never let a regression open a non-test DB."""
    connect = sqlite3.connect
    opened = []

    def observed(path, *args, **kwargs):
        opened.append(path)
        if kwargs.get('uri'):
            assert str(path).partition('?')[0].startswith(tmp_path.as_uri() + '/')
        else:
            assert Path(path).resolve().is_relative_to(tmp_path)
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, 'connect', observed)
    return opened


def ready_database(db):
    initialize(db)
    # Both an edited seed and an intentionally deleted seed must stay as-is.
    with transaction(db) as conn:
        conn.execute("UPDATE products SET price = 41000 WHERE sku = 'whole'")
        conn.execute("DELETE FROM products WHERE sku = 'rice'")


def snapshot(db):
    with closing(sqlite3.connect(f'{db.as_uri()}?mode=ro', uri=True)) as conn:
        return conn.execute('PRAGMA user_version').fetchone()[0], tuple(conn.iterdump())


@pytest.fixture
def board(app_factory, monkeypatch, tmp_path):
    db = tmp_path / 'board.sqlite3'
    ready_database(db)
    service = Restaurant(db)
    customer = service.register_customer('Cliente sintético', 123, '3000000000', ADDRESS)
    order = service.create_order(customer, ADDRESS, 'synthetic-boundary-order')
    service.add_product(order, 1, 1)
    service.confirm_order(order)
    monkeypatch.setenv('POLLOSMART_DB', str(db))
    return db, order


def submit(app, password=PASSWORD):
    app.text_input[0].set_value(password)
    return next(button for button in app.button if button.label == 'Ingresar').click().run()


def assert_login(app, error=None):
    assert not app.exception
    assert [element.value for element in app.error] == ([error] if error else [])
    assert [element.value for element in app.title] == ['PolloSmart AI']
    assert [field.label for field in app.text_input] == ['Contraseña administrativa']
    assert [button.label for button in app.button] == ['Ingresar']
    assert not app.sidebar.radio and not app.sidebar.number_input
    assert not app.text and not app.metric


def assert_home(app):
    assert not app.exception and not app.error
    assert [element.value for element in app.title] == ['Tablero de turno']
    assert app.sidebar.radio(key='navigation').value == 'Inicio'
    assert app.sidebar.number_input(key='waiting-threshold').value == 15
    assert not any(ADDRESS in element.value for element in app.text)


def open_order(app, order):
    app.sidebar.number_input(key='waiting-threshold').set_value(2).run()
    app.sidebar.radio(key='navigation').set_value('Pedidos').run()
    app.button(key=f'open-{order}').click().run()
    assert not app.exception and not app.error
    assert app.sidebar.radio(key='navigation').value == 'Pedidos'
    assert app.sidebar.number_input(key='waiting-threshold').value == 2
    assert any(ADDRESS in element.value for element in app.text)


def test_missing_verifier_never_opens_db_and_revokes_preexisting_session(
    app_factory, board, db_access, monkeypatch,
):
    db, order = board
    verifier = make_password_hash(PASSWORD)
    before = snapshot(db)
    monkeypatch.delenv('POLLOSMART_ADMIN_PASSWORD_HASH')
    db_access.clear()
    app = app_factory()
    assert not app.exception and [element.value for element in app.error] == [SETUP]
    assert not app.text_input and not app.sidebar.radio and not db_access
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', verifier)
    open_order(submit(app.run()), order)

    monkeypatch.delenv('POLLOSMART_ADMIN_PASSWORD_HASH')
    db_access.clear()
    app.run()
    assert not app.exception and [element.value for element in app.error] == [SETUP]
    assert not app.text and not app.text_input and not app.sidebar.radio and not db_access
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', verifier)
    app.run()
    assert_login(app)
    assert not db_access
    assert_home(submit(app))
    assert snapshot(db) == before


def test_correct_password_cannot_bypass_cooldown(app_factory, board, db_access, monkeypatch):
    db, _ = board
    before = snapshot(db)
    now = monotonic()
    monkeypatch.setattr(dashboard, 'monotonic', lambda: now)
    verify = dashboard.verify_password

    def slow_rejection(password, verifier):
        nonlocal now
        result = verify(password, verifier)
        if not result:
            now += 2  # Model verification taking longer than the retry interval.
        return result

    monkeypatch.setattr(dashboard, 'verify_password', slow_rejection)
    db_access.clear()
    app = app_factory()
    assert_login(submit(app, 'incorrecta'), 'No se pudo iniciar sesión.')
    assert not db_access
    now += 0.5
    assert_login(submit(app), COOLDOWN)
    assert not db_access
    now += 0.5
    assert_home(submit(app))
    assert snapshot(db) == before


def test_expired_session_returns_to_login_and_clears_protected_state(
    app_factory, board, db_access, monkeypatch,
):
    db, order = board
    before = snapshot(db)
    now = monotonic()
    monkeypatch.setattr(dashboard, 'monotonic', lambda: now)
    app = submit(app_factory())
    open_order(app, order)
    db_access.clear()
    now += 3600
    assert_login(app.run())
    assert not db_access
    assert_home(submit(app))
    app.sidebar.radio(key='navigation').set_value('Pedidos').run()
    assert app.button(key=f'open-{order}') and not any(ADDRESS in e.value for e in app.text)
    assert snapshot(db) == before


def test_verifier_rotation_invalidates_old_session(app_factory, board, db_access, monkeypatch):
    db, order = board
    before = snapshot(db)
    app = submit(app_factory())
    open_order(app, order)
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(NEW_PASSWORD))
    now = monotonic()
    monkeypatch.setattr(dashboard, 'monotonic', lambda: now)
    db_access.clear()
    assert_login(app.run())
    assert_login(submit(app), 'No se pudo iniciar sesión.')
    assert not db_access
    now += 1
    assert_home(submit(app, NEW_PASSWORD))
    assert snapshot(db) == before


def test_nonlocal_bind_stops_before_login_or_db_access(app_factory, board, db_access, monkeypatch):
    db, order = board
    before = snapshot(db)
    app = submit(app_factory())
    open_order(app, order)
    get_option = st.get_option
    monkeypatch.setattr(st, 'get_option', lambda key: '0.0.0.0' if key == 'server.address' else get_option(key))
    db_access.clear()
    for blocked in (app.run(), app_factory()):
        assert not blocked.exception
        assert [element.value for element in blocked.error] == ['PolloSmart solo admite acceso desde localhost.']
        assert not blocked.title and not blocked.text_input and not blocked.button
        assert not blocked.sidebar.radio and not blocked.metric and not blocked.text
    assert not db_access
    assert snapshot(db) == before


def test_independent_sessions_keep_auth_navigation_order_and_alerts_isolated(
    app_factory, board, db_access,
):
    db, order = board
    before = snapshot(db)
    first = submit(app_factory())
    open_order(first, order)
    db_access.clear()
    second = app_factory()
    assert_login(second)
    assert not db_access
    assert_home(submit(second))
    second.sidebar.radio(key='navigation').set_value('Pedidos').run()
    assert second.button(key=f'open-{order}') and not any(ADDRESS in e.value for e in second.text)
    first.run()
    assert first.sidebar.radio(key='navigation').value == 'Pedidos'
    assert first.sidebar.number_input(key='waiting-threshold').value == 2
    assert any(ADDRESS in element.value for element in first.text)
    next(button for button in second.sidebar.button if button.label == 'Cerrar sesión').click().run()
    assert_login(second)
    assert any(ADDRESS in element.value for element in first.run().text)
    assert snapshot(db) == before


def test_future_schema_fails_without_modifying_data_or_schema(tmp_path):
    db = tmp_path / 'future.sqlite3'
    ready_database(db)
    with transaction(db) as conn:
        conn.execute('CREATE TABLE future_records (note TEXT)')
        conn.execute("INSERT INTO future_records VALUES ('synthetic future row')")
        conn.execute('PRAGMA user_version = 5')
    before = snapshot(db), db.read_bytes()
    with pytest.raises(ValueError, match='^Unsupported database schema$'):
        initialize(db)
    assert (snapshot(db), db.read_bytes()) == before
    assert list(tmp_path.iterdir()) == [db]


def test_repeated_initialize_preserves_ready_rows_and_version(tmp_path):
    db = tmp_path / 'ready.sqlite3'
    ready_database(db)
    before = snapshot(db), db.read_bytes()
    assert before[0][0] == 4
    for _ in range(2):
        initialize(db)
        assert (snapshot(db), db.read_bytes()) == before
    assert list(tmp_path.iterdir()) == [db]


@pytest.fixture
def short_busy_timeout(monkeypatch):
    connect = sqlite3.connect

    def bounded(*args, **kwargs):
        kwargs.setdefault('timeout', 0.05)
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, 'connect', bounded)


def test_ready_initialize_serializes_with_writer(tmp_path, short_busy_timeout):
    # Spaces and URI metacharacters must still identify the same file.
    db = tmp_path / 'ready #?.sqlite3'
    ready_database(db)
    before = snapshot(db), db.read_bytes()
    with closing(sqlite3.connect(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        writer.execute("UPDATE products SET price = 42000 WHERE sku = 'whole'")
        with pytest.raises(sqlite3.OperationalError, match='^database is locked$') as busy:
            initialize(db)
        assert busy.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        assert writer.in_transaction
        assert writer.execute("SELECT price FROM products WHERE sku = 'whole'").fetchone() == (42000,)
        writer.rollback()
    assert initialize(db) is None
    assert (snapshot(db), db.read_bytes()) == before
    assert list(tmp_path.iterdir()) == [db]


@pytest.mark.parametrize('ddl', [
    'DROP TABLE telegram_outbox',
    'ALTER TABLE cancellation_requests DROP COLUMN rejected_by',
    'DROP INDEX payments_by_order',
    'DROP INDEX telegram_outbox_pending; CREATE INDEX telegram_outbox_pending ON telegram_outbox(id)',
])
def test_incomplete_current_schema_still_takes_locked_path(tmp_path, short_busy_timeout, ddl):
    db = tmp_path / 'incomplete.sqlite3'
    ready_database(db)
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(ddl)
    before = snapshot(db), db.read_bytes()
    with closing(sqlite3.connect(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        with pytest.raises(sqlite3.OperationalError, match='^database is locked$') as busy:
            initialize(db)
        assert busy.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        assert writer.in_transaction
    assert (snapshot(db), db.read_bytes()) == before
    assert list(tmp_path.iterdir()) == [db]


def test_second_authenticated_rerun_does_not_reseed_or_mutate_ready_db(app_factory, board):
    db, _ = board
    before = snapshot(db), db.read_bytes()
    app = submit(app_factory())
    assert_home(app)
    assert (snapshot(db), db.read_bytes()) == before
    assert_home(app.run())
    assert (snapshot(db), db.read_bytes()) == before
    assert list(db.parent.iterdir()) == [db]


def test_db_configuration_matrix(app_factory, db_access, monkeypatch, tmp_path, subtests):
    for case, error in (
        ('unset', ABSOLUTE), ('relative', ABSOLUTE), ('missing file', MISSING),
        ('directory', MISSING), ('corrupt file', UNREADABLE),
        ('locked database', UNREADABLE), ('valid absolute database', None),
    ):
        with subtests.test(case=case), monkeypatch.context() as env:
            app = app_factory()
            assert_login(app)
            db = tmp_path / f'{case}.sqlite3'
            if case == 'unset':
                env.delenv('POLLOSMART_DB')
            else:
                env.setenv('POLLOSMART_DB', db.name if case == 'relative' else str(db))
            if case == 'directory':
                db.mkdir()
            elif case == 'corrupt file':
                db.write_bytes(b'This synthetic file is not a SQLite database.')
            elif case in ('locked database', 'valid absolute database'):
                ready_database(db)
            before = {p.name: p.read_bytes() if p.is_file() else None for p in tmp_path.iterdir()}
            db_access.clear()
            if case == 'locked database':
                with closing(sqlite3.connect(db)) as lock:
                    lock.execute('BEGIN EXCLUSIVE')
                    db_access.clear()
                    submit(app)
            else:
                submit(app)
            if error is None:
                assert_home(app)
            else:
                assert not app.exception and [element.value for element in app.error] == [error]
                assert not app.title and not app.sidebar.radio and not app.metric and not app.text
                assert not app.text_input and not app.button
            assert bool(db_access) == (case in ('corrupt file', 'locked database', 'valid absolute database'))
            assert {p.name: p.read_bytes() if p.is_file() else None for p in tmp_path.iterdir()} == before
            if case == 'directory':
                assert not list(db.iterdir())
