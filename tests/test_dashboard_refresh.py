"""Refresh contracts using real Streamlit reruns and synthetic SQLite data."""
from datetime import timedelta

import streamlit as st
from streamlit.testing.v1 import AppTest

from dashboard import main, ui
from dashboard.auth import make_password_hash
from test_dashboard_auth_db import PASSWORD, assert_login, dashboard_entrypoint, submit
from test_dashboard_orders import DAY, MIDNIGHT, board, ids, snapshot  # board is a pytest fixture


def click(app, label):
    return next(button for button in app.button if button.label == label).click().run()


def track_fragments(monkeypatch):
    fragment = st.fragment
    runs = []

    def observed(*, run_every):
        def decorate(render):
            @fragment(run_every=run_every)
            def region():
                runs.append(run_every)
                render()

            return region

        return decorate

    monkeypatch.setattr(st, 'fragment', observed)
    return runs


def test_open_forms_survive_full_reruns_outside_automatic_listing(board, monkeypatch):
    order = board.create()
    runs = track_fragments(monkeypatch)
    app = board.open()
    assert ids(app) == [order] and runs == [ui.REFRESH_SECONDS]
    app.button(key=f'open-{order}').click().run()
    assert app.checkbox(key='auto-refresh').value
    # No list-refresh control or automatic listing is mounted behind the form.
    assert all(button.label != 'Actualizar listado' for button in app.button)
    listing_runs = runs.copy()
    draft = 'Motivo sintético aún no confirmado'
    app.text_area[0].set_value(draft)
    click(app, 'Cancelar pedido')  # Send the draft without authorizing a write.
    assert [error.value for error in app.error] == ['Confirmá la operación e ingresá el motivo si vas a cancelar.']
    app.number_input(key='waiting-threshold').set_value(9).run()
    # AppTest sends in-form changes only on submission. The rejected draft
    # remains editable, and the state form is still present after outside reruns.
    app.run()
    assert not app.exception and not app.error
    assert app.text_area[0].value == draft
    confirmation = app.checkbox(key=f'confirm-next-{order}-EN_ESPERA')
    assert confirmation.label == 'Confirmo el cambio de estado' and not confirmation.value
    assert app.subheader[0].value == f'Pedido #{order} · En espera'
    assert runs == listing_runs
    assert snapshot(board.path) == board.before

    click(app, 'Volver al listado')
    click(app, 'Actualizar listado')
    assert ids(app) == [order] and not app.text_area
    assert len(runs) > len(listing_runs)


def test_fragment_expiry_blocks_detail_action_and_requires_new_login(board, monkeypatch, tmp_path):
    order = board.create()
    board.observe()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', make_password_hash(PASSWORD))
    monkeypatch.setenv('POLLOSMART_DB', str(board.path))
    get_option = st.get_option
    monkeypatch.setattr(st, 'get_option', lambda key: '127.0.0.1' if key == 'server.address' else get_option(key))
    now = 100.0
    checks = []

    def refresh_clock():
        checks.append(now)
        return now

    monkeypatch.setattr(main, 'monotonic', lambda: now)
    monkeypatch.setattr(ui, 'monotonic', refresh_clock)
    app = submit(AppTest.from_function(dashboard_entrypoint).run())
    assert {metric.label for metric in app.metric} == {
        'Ventas', 'Utilidad estimada', 'Pedidos activos', 'Pollos equivalentes vendidos',
    }
    app.sidebar.radio(key='navigation').set_value('Pedidos').run()
    app.text_input(key='Pedidos-search').set_value(f'#{order}').run()
    app.button(key=f'open-{order}').click().run()
    assert 'Nota sintética reservada' in app.text[0].value
    click(app, 'Volver al listado')
    assert ids(app) == [order] and checks[-1] == now

    now += 3600
    checks.clear()
    app.button(key=f'open-{order}').click().run()
    assert checks == [now]  # The real fragment checked expiry before the full rerun.
    assert_login(app)
    assert not app.subheader and not app.text_area
    submit(app)
    assert app.sidebar.radio(key='navigation').value == 'Inicio' and app.metric
    app.sidebar.radio(key='navigation').set_value('Pedidos').run()
    assert app.text_input(key='Pedidos-search').value == ''
    assert ids(app) == [order] and not app.text_area
    assert all('Nota sintética reservada' not in item.value for item in app.text)


def test_manual_refresh_and_streamlit_version_gate(board, monkeypatch, subtests):
    existing = board.create(method='transferencia')
    for available in (False, True):
        with subtests.test(fragment_available=available), monkeypatch.context() as streamlit:
            if available:
                runs = track_fragments(streamlit)
            else:
                streamlit.delattr(st, 'fragment')
            before = snapshot(board.path), board.path.read_bytes()
            app = AppTest.from_string(f'''
from dashboard.ui import alert_settings
from dashboard.views.orders import orders
alert_settings()
orders({str(board.path)!r}, 'Pedidos', expiry=float('inf'))
''').run()
            assert ids(app) == [existing]
            if available:
                assert runs == [ui.REFRESH_SECONDS]
                app.checkbox(key='auto-refresh').uncheck().run()
            else:
                assert [box.key for box in app.checkbox] == ['Pedidos-unpaid']  # No auto-refresh toggle.
                assert 'Esta versión admite solo actualización manual.' in [caption.value for caption in app.caption]
            app.text_input(key='Pedidos-search').set_value('Persona')
            app.multiselect(key='Pedidos-states').set_value(['EN_ESPERA'])
            app.selectbox(key='Pedidos-method').set_value('transferencia').run()
            assert ids(app) == [existing]
            assert app.date_input(key='Pedidos-start').value == DAY
            assert (snapshot(board.path), board.path.read_bytes()) == before

            yesterday = DAY - timedelta(days=1)
            expected = [existing]
            if available:
                assert runs == [ui.REFRESH_SECONDS]
                external = board.create(method='transferencia')
                earlier = MIDNIGHT - timedelta(days=1)
                older = board.create(created=earlier, confirmed=earlier, method='transferencia')
                expected = [older, existing, external]
                before = snapshot(board.path), board.path.read_bytes()
                app.number_input(key='waiting-threshold').set_value(21).run()
                assert ids(app) == [existing]
                assert app.date_input(key='Pedidos-start').value == DAY
                assert (snapshot(board.path), board.path.read_bytes()) == before
            click(app, 'Actualizar listado')
            assert app.date_input(key='Pedidos-start').value == (yesterday if available else DAY)
            assert app.date_input(key='Pedidos-end').value == DAY
            assert ids(app) == expected
            assert app.text_input(key='Pedidos-search').value == 'Persona'
            assert app.multiselect(key='Pedidos-states').value == ['EN_ESPERA']
            assert app.selectbox(key='Pedidos-method').value == 'transferencia'
            assert (snapshot(board.path), board.path.read_bytes()) == before
            if available:
                app.date_input(key='Pedidos-start').set_value(DAY).run()
                assert ids(app) == [existing, external]
                click(app, 'Actualizar listado')
                assert (app.date_input(key='Pedidos-start').value, app.date_input(key='Pedidos-end').value) == (DAY, DAY)
                assert ids(app) == [existing, external]
                assert (snapshot(board.path), board.path.read_bytes()) == before
                assert runs == [ui.REFRESH_SECONDS]
                app.checkbox(key='auto-refresh').check().run()
                assert runs == [ui.REFRESH_SECONDS, ui.REFRESH_SECONDS]
                assert ids(app) == [existing, external]
                assert (snapshot(board.path), board.path.read_bytes()) == before
