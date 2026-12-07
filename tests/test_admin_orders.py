import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import AsyncMock

import pytest

from app.database.sqlite import initialize, transaction
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant


@pytest.fixture
def service(tmp_path):
    path = tmp_path / 'test.sqlite3'
    initialize(path)
    return Restaurant(path)


def order(service, key='order'):
    customers = CustomerOrders(service, 0)
    draft = customers.draft(123, create=True)
    order_id = draft['id']
    draft = customers.item(123, order_id, customers.products()[0]['id'], 1, 'add')
    customers.confirm(123, order_id, key.encode().hex().ljust(32, '0'), draft,
                      ('Ana', '1234567', 'Calle 1', '', 'efectivo'))
    return order_id


def test_concurrent_v2_migration_repairs_only_confirmed_unpaid(tmp_path):
    path = tmp_path / 'legacy.sqlite3'
    schema = Path(__file__).resolve().parents[1] / 'app' / 'database' / 'schema.sql'
    with sqlite3.connect(path) as db:
        db.executescript(schema.read_text())
        db.executescript('''
            PRAGMA user_version = 2;
            INSERT INTO customers (id, name, telegram_id, phone, address) VALUES (1, 'Ana', 123, '1234567', 'Calle 1');
            INSERT INTO orders (id, customer_id, request_key, address, delivery_fee, discount, checkout_key)
                VALUES (1, 1, 'one', 'Calle 1', 0, 0, 'confirmation'), (2, 1, 'two', 'Calle 1', 0, 0, NULL),
                       (3, 1, 'three', 'Calle 1', 0, 0, NULL), (4, 1, 'four', 'Calle 1', 0, 0, 'other');
            INSERT INTO order_history (order_id, old_status, new_status, actor) VALUES
                (1, 'EN_ESPERA', 'BORRADOR', 'migracion_v2'), (2, NULL, 'EN_ESPERA', 'sistema'),
                (2, 'EN_ESPERA', 'BORRADOR', 'migracion_v2'), (3, 'BORRADOR', 'EN_ESPERA', 'cliente'),
                (3, 'EN_ESPERA', 'BORRADOR', 'migracion_v2'), (4, NULL, 'BORRADOR', 'cliente');
        ''')
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(initialize, [path, path]))
    service = Restaurant(path)
    assert [service.get_order(i)['status'] for i in range(1, 5)] == ['EN_ESPERA', 'BORRADOR', 'EN_ESPERA', 'BORRADOR']
    assert [(h['actor'], h['new_status']) for h in service.history(3)] == [
        ('cliente', 'EN_ESPERA'), ('migracion_v2', 'BORRADOR'), ('migracion_v3', 'EN_ESPERA')]
    assert service.get_order(1)['payments'] == []
    with transaction(path, write=False) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 3
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    backup, = tmp_path.glob('legacy.sqlite3.*.bak')
    with sqlite3.connect(f'{backup.as_uri()}?mode=ro', uri=True) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (2,)
        assert db.execute('SELECT DISTINCT status FROM orders').fetchall() == [('BORRADOR',)]


def test_v1_confirmation_survives_and_backup_is_required(tmp_path, monkeypatch):
    from app.database import sqlite

    path = tmp_path / 'v1.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript(Path(__file__).with_name('schema_v1.sql').read_text())
        db.executescript('''
            PRAGMA user_version = 1;
            INSERT INTO customers (id, name, telegram_id, phone, address) VALUES (1, 'Ana', 123, '1234567', 'Calle 1');
            INSERT INTO orders (id, customer_id, request_key, address, delivery_fee, discount)
                VALUES (1, 1, 'one', 'Calle 1', 0, 0);
            INSERT INTO order_history (order_id, old_status, new_status, actor)
                VALUES (1, 'BORRADOR', 'EN_ESPERA', 'cliente');
        ''')

    def fail_backup(*args, **kwargs):
        raise OSError('backup unavailable')

    with monkeypatch.context() as patch:
        patch.setattr(sqlite, 'mkstemp', fail_backup)
        with pytest.raises(OSError, match='backup unavailable'):
            initialize(path)
    with transaction(path, write=False) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 1
    initialize(path)
    assert Restaurant(path).get_order(1)['status'] == 'EN_ESPERA'
    assert [h['new_status'] for h in Restaurant(path).history(1)] == ['EN_ESPERA']
    backup, = tmp_path.glob('v1.sqlite3.*.bak')
    with sqlite3.connect(f'{backup.as_uri()}?mode=ro', uri=True) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (1,)


def test_transition_retries_and_concurrent_delivery(service):
    from app.telegram_bot.outbox import deliver_pending

    order_id = order(service)
    assert [o['id'] for o in service.list_orders(status='EN_ESPERA')] == [order_id]
    before = service.history(order_id)
    with pytest.raises(ValueError, match='Invalid or unauthorized order transition'):
        service.update_status(order_id, 'ENVIADO', actor='administrador')
    assert service.history(order_id) == before
    assert service.get_order(order_id)['status'] == 'EN_ESPERA'
    for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
        service.update_status(order_id, status, actor='administrador')
        with pytest.raises(ValueError, match='Invalid or unauthorized order transition'):
            service.update_status(order_id, status, actor='administrador')
    assert service.list_orders(status='EN_ESPERA') == []
    assert [o['id'] for o in service.list_orders(status='COMPLETADO')] == [order_id]
    assert [h['new_status'] for h in service.history(order_id)] == [
        'BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO']

    async def send():
        calls = []

        async def sender(**payload):
            calls.append(payload)
            await asyncio.sleep(0)

        await asyncio.gather(*(deliver_pending(service.path, sender, now=lambda: 100) for _ in range(2)))
        await deliver_pending(service.path, sender, now=lambda: 100)
        assert calls == [{'chat_id': 123, 'text': f'Pedido #{order_id} · {message}'}
                         for message in ('¡Tu pedido ha sido aceptado! Estamos preparando tu comida.',
                                         '¡Tu pedido está en camino!',
                                         'Tu pedido ha sido completado. Gracias por elegir PolloSmart.')]

    asyncio.run(send())


def test_cancel_approve_reject_and_retry(service):
    from app.telegram_bot.outbox import deliver_pending

    customer = CustomerOrders(service, 0)
    approved, rejected, cancelled = [order(service, k) for k in ('approve', 'reject', 'cancel')]
    for order_id in (approved, rejected):
        service.update_status(order_id, 'EN_PROCESO', actor='administrador')
        customer.cancel(123, order_id, 'Cambio de planes')
    assert {o['id'] for o in service.list_orders(cancellation_pending=True)} == {approved, rejected}
    service.resolve_cancellation_request(approved, approve=True, incurred_cost=100)
    service.resolve_cancellation_request(rejected, approve=False)
    service.cancel_order(cancelled, 'Sin stock', 'administrador')
    assert service.list_orders(cancellation_pending=True) == []
    assert service.get_order(approved)['cancellation']['incurred_cost'] == 100
    assert service.get_order(approved)['cancellation_request']['status'] == 'APROBADA'
    detail = service.get_order(rejected)
    assert (detail['status'], detail['cancellation'], detail['cancellation_request']['status']) == (
        'EN_PROCESO', None, 'RECHAZADA')
    assert customer.status(123, rejected)['cancellation_pending'] is False
    assert customer.cancel(123, rejected, 'Cambio de planes') == 'La solicitud de cancelación fue rechazada.'
    with pytest.raises(ValueError, match='No pending cancellation request'):
        service.resolve_cancellation_request(rejected, approve=False)
    assert service.get_order(rejected) == detail

    async def send():
        sender = AsyncMock(side_effect=RuntimeError('temporary'))
        await deliver_pending(service.path, sender, now=lambda: 100)
        assert sender.await_count == 3  # first outstanding event for each order
        sender.reset_mock(side_effect=True)
        await deliver_pending(service.path, sender, now=lambda: 101)
        sender.assert_not_awaited()
        await deliver_pending(service.path, sender, now=lambda: 120)
        assert sorted(call.kwargs['text'] for call in sender.await_args_list) == sorted([
            f'Pedido #{approved} · ¡Tu pedido ha sido aceptado! Estamos preparando tu comida.',
            f'Pedido #{rejected} · ¡Tu pedido ha sido aceptado! Estamos preparando tu comida.',
            f'Pedido #{approved} · Aprobamos tu solicitud de cancelación. Tu pedido ha sido cancelado.',
            f'Pedido #{rejected} · Tu solicitud de cancelación fue rechazada.',
            f'Pedido #{cancelled} · Tu pedido ha sido cancelado.'])
        assert all(c.kwargs['chat_id'] == 123 for c in sender.await_args_list)

    asyncio.run(send())


def test_concurrent_approval_and_stale_rejection_cannot_duplicate_resolution(service):
    from app.telegram_bot.outbox import deliver_pending

    order_id = order(service)
    service.update_status(order_id, 'EN_PROCESO', actor='administrador')
    customer = CustomerOrders(service, 0)
    customer.cancel(123, order_id, 'Cambio de planes')
    history_before = service.history(order_id)
    barrier = Barrier(2, timeout=5)

    def approve(_):
        barrier.wait()
        try:
            return Restaurant(service.path).resolve_cancellation_request(order_id, approve=True)
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(approve, range(2)))
    assert results.count(None) == 1 and results.count('No pending cancellation request') == 1
    detail = service.get_order(order_id)
    history = service.history(order_id)
    assert detail['status'] == 'CANCELADO' and detail['payments'] == []
    assert detail['cancellation']['reason'] == 'Cambio de planes'
    assert detail['cancellation_request']['status'] == 'APROBADA'
    assert not customer.status(123, order_id)['cancellation_pending']
    assert history[:-1] == history_before
    assert (history[-1]['old_status'], history[-1]['new_status'], history[-1]['actor']) == (
        'EN_PROCESO', 'CANCELADO', 'administrador')
    before = service.path.read_bytes()
    with pytest.raises(ValueError) as exc:
        service.resolve_cancellation_request(order_id, approve=False)
    assert str(exc.value) == 'No pending cancellation request'
    assert service.path.read_bytes() == before
    assert (service.get_order(order_id), service.history(order_id)) == (detail, history)
    sender = AsyncMock()
    asyncio.run(deliver_pending(service.path, sender, now=lambda: 100))
    assert [call.kwargs for call in sender.await_args_list] == [
        {'chat_id': 123, 'text': f'Pedido #{order_id} · ¡Tu pedido ha sido aceptado! Estamos preparando tu comida.'},
        {'chat_id': 123, 'text': f'Pedido #{order_id} · Aprobamos tu solicitud de cancelación. Tu pedido ha sido cancelado.'},
    ]


def test_foreign_and_unknown_orders_return_the_same_customer_denial(service):
    order_id = order(service)
    customer = CustomerOrders(service, 0)
    other = 456
    customer.draft(other, create=True)
    assert customer.orders(other) == []
    assert customer.status(123, order_id)['status'] == 'EN_ESPERA'
    before = service.path.read_bytes()
    for reason, error in ((' ', 'Expected non-empty text'), ('x' * 301, 'El motivo puede tener hasta 300 caracteres.')):
        with pytest.raises(ValueError) as exc:
            customer.cancel(123, order_id, reason)
        assert str(exc.value) == error
        assert service.path.read_bytes() == before
    denial = 'No encontré ese pedido entre tus pedidos.'
    for target in (order_id, order_id + 100):
        for operation in (lambda: customer.status(other, target),
                          lambda: customer.cancel(other, target, 'Cambio de planes'),
                          lambda: customer.cancel(other, target, ' '),
                          lambda: customer.cancel(other, target, 'x' * 301)):
            with pytest.raises(ValueError) as exc:
                operation()
            assert str(exc.value) == denial
            assert service.path.read_bytes() == before


def test_existing_application_recovers_an_interrupted_claim(service, monkeypatch):
    from app.telegram_bot.main import build_application
    from app.telegram_bot.outbox import LEASE_SECONDS, deliver_pending

    order_id = order(service)
    service.update_status(order_id, 'EN_PROCESO', actor='administrador')
    app = build_application('123456:placeholder', service.path)
    attempted = asyncio.Event()

    async def interrupted_send(**kwargs):
        attempted.set()
        await asyncio.Future()

    async def exercise():
        sender = AsyncMock()
        monkeypatch.setattr(type(app.bot), 'send_message', staticmethod(interrupted_send))
        await app.post_init(app)
        await asyncio.wait_for(attempted.wait(), timeout=2)
        await app.post_stop(app)
        import time
        now = int(time.time())
        await deliver_pending(service.path, sender, now=lambda: now)
        sender.assert_not_awaited()
        await deliver_pending(service.path, sender, now=lambda: now + LEASE_SECONDS)
        sender.assert_awaited_once_with(chat_id=123, text=f'Pedido #{order_id} · ¡Tu pedido ha sido aceptado! Estamos preparando tu comida.')

    asyncio.run(exercise())


def test_enqueue_error_rolls_back_transition(service):
    order_id = order(service)
    before = service.history(order_id)
    with transaction(service.path) as db:
        db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON telegram_outbox BEGIN SELECT RAISE(ABORT, 'outbox failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match='outbox failed'):
        service.update_status(order_id, 'EN_PROCESO', actor='administrador')
    assert service.history(order_id) == before
    assert service.get_order(order_id)['status'] == 'EN_ESPERA'


def test_tilde_database_path_is_canonical(tmp_path, monkeypatch):
    from app.database.sqlite import configured_db_path

    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('POLLOSMART_DB', '~/shared.sqlite3')
    assert configured_db_path() == tmp_path / 'shared.sqlite3'


def test_waiting_v1_order_with_payment_preference_does_not_require_received_payment(tmp_path):
    path = tmp_path / 'legacy.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript(Path(__file__).with_name('schema_v1.sql').read_text())
        db.executescript('''
            PRAGMA user_version = 1;
            INSERT INTO customers (id, name, telegram_id, phone, address)
                VALUES (1, 'Customer', 1, '1234567', 'Test street');
            INSERT INTO orders (id, customer_id, request_key, address, delivery_fee, discount, payment_method)
                VALUES (1, 1, 'legacy-cash', 'Test street', 0, 0, 'efectivo');
            INSERT INTO order_history (order_id, old_status, new_status, actor)
                VALUES (1, NULL, 'EN_ESPERA', 'sistema');
        ''')
    initialize(path)
    order = Restaurant(path).get_order(1)
    assert (order['status'], order['payment_status'], order['payments']) == ('EN_ESPERA', 'PENDIENTE', [])
