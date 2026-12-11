"""Comprobantes de transferencia: servicio, bot (Telegram simulado), migración v3 → v4 y panel."""
import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from streamlit.testing.v1 import AppTest
from telegram.error import TelegramError

from app.database.sqlite import initialize
from app.services.customer_orders import MAX_RECEIPTS, CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.handlers import ATTACHMENT_REPLY, NO_ORDER_REPLY, handle_attachment
from app.telegram_bot.main import build_application, receipts_chat_id
from app.telegram_bot.messages import RECEIPT_HINT
from app.tools.customer_tools import CustomerTools


@pytest.fixture
def env(tmp_path):
    path = tmp_path / 'receipts.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    conversation = CustomerConversation(CustomerOrders(restaurant, 5000))

    def order(sender=123, payment='transferencia', text='2 pollos enteros'):
        session = {}

        def say(message):
            return asyncio.run(conversation.respond(sender, session, message=message))
        say(text)
        say('/finalizar')
        for value in ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'):
            say(value)
        summary = asyncio.run(conversation.respond(sender, session, callback=f'payment:{payment}'))
        confirm = next(d for _, d in summary.buttons if d.startswith('confirm:'))
        reply = asyncio.run(conversation.respond(sender, session, callback=confirm))
        return int(reply.text.split('#')[1].split('.')[0]), reply

    return SimpleNamespace(path=path, restaurant=restaurant, conversation=conversation, order=order,
                           tools=lambda sender=123: CustomerTools(conversation.orders, sender))


def receipts(path):
    with sqlite3.connect(path) as db:
        return db.execute('SELECT order_id, kind, file_unique_id, forwarded_at FROM payment_receipts ORDER BY id').fetchall()


# --- Servicio ------------------------------------------------------------------------------------------------

def test_receipt_goes_to_latest_unpaid_order_preferring_transfer(env):
    transfer, _ = env.order(payment='transferencia')
    env.order(payment='efectivo', text='1 pollo entero')
    result = env.tools().attach_receipt('file-1', 'u-1', 'foto')
    assert result == {'order_id': transfer, 'total': 83000, 'receipt_id': 1, 'new': True}


def test_caption_number_selects_that_order(env):
    first, _ = env.order()
    env.order(text='1 pollo entero')
    assert env.tools().attach_receipt('f', 'u', 'foto', first)['order_id'] == first


def test_someone_elses_order_number_is_not_used(env):
    other, _ = env.order(sender=1)
    assert env.tools(2).attach_receipt('f', 'u', 'foto', other) is None
    assert receipts(env.path) == []


def test_paid_cancelled_and_draft_orders_are_not_eligible(env):
    paid, _ = env.order()
    env.restaurant.register_payment(paid, 'transferencia', 83000)
    cancelled, _ = env.order(text='1 pollo entero')
    env.restaurant.cancel_order(cancelled, 'motivo', 'administrador')
    asyncio.run(env.conversation.respond(123, {}, message='1 gaseosa personal'))  # Draft.
    assert env.tools().attach_receipt('f', 'u', 'foto') is None


def test_partial_payment_still_accepts_receipt(env):
    order_id, _ = env.order()
    env.restaurant.register_payment(order_id, 'transferencia', 40000)
    assert env.tools().attach_receipt('f', 'u', 'foto')['order_id'] == order_id


def test_same_file_twice_is_stored_once(env):
    env.order()
    env.tools().attach_receipt('f', 'u', 'foto')
    assert env.tools().attach_receipt('f-otra-ref', 'u', 'foto')['new'] is False
    assert len(receipts(env.path)) == 1


def test_receipts_per_order_are_limited(env):
    env.order()
    for n in range(MAX_RECEIPTS):
        env.tools().attach_receipt(f'f{n}', f'u{n}', 'foto')
    with pytest.raises(ValueError, match='Ya recibimos'):
        env.tools().attach_receipt('extra', 'u-extra', 'foto')
    assert len(receipts(env.path)) == MAX_RECEIPTS


@pytest.mark.parametrize('file_id, unique_id, kind', [('', 'u', 'foto'), ('f', '', 'foto'), ('f', 'u', 'video'),
                                                      ('f' * 301, 'u', 'foto'), (None, 'u', 'foto')])
def test_invalid_file_data_is_rejected(env, file_id, unique_id, kind):
    env.order()
    with pytest.raises(ValueError):
        env.tools().attach_receipt(file_id, unique_id, kind)


def test_huge_order_number_in_caption_is_ignored_safely(env):
    env.order()
    assert env.tools().attach_receipt('f', 'u', 'foto', 10 ** 20) is None


# --- Bot ---------------------------------------------------------------------------------------------------------

def telegram_update(*, photo=True, document=None, caption=None, chat_type='private', is_bot=False):
    reply_text = AsyncMock()
    message = SimpleNamespace(text=None, caption=caption, message_id=77, reply_text=reply_text,
                              photo=[SimpleNamespace(file_id='small', file_unique_id='us'),
                                     SimpleNamespace(file_id='large', file_unique_id='ul')] if photo else [],
                              document=document)
    return SimpleNamespace(effective_chat=SimpleNamespace(type=chat_type, id=123),
                           effective_user=SimpleNamespace(id=123, is_bot=is_bot),
                           effective_message=message), reply_text


def context(env, chat=-100500, copy=None):
    bot = SimpleNamespace(copy_message=copy or AsyncMock())
    return SimpleNamespace(bot=bot, bot_data={'conversation': env.conversation, 'receipts_chat': chat})


def test_photo_is_linked_confirmed_and_copied_to_restaurant(env):
    order_id, _ = env.order()
    update, reply_text = telegram_update(caption='mi dirección es privada')
    ctx = context(env)
    asyncio.run(handle_attachment(update, ctx))
    assert reply_text.await_args.args[0].startswith(f'📎 Recibimos tu comprobante para el pedido #{order_id}')
    kwargs = ctx.bot.copy_message.await_args.kwargs
    assert (kwargs['chat_id'], kwargs['from_chat_id'], kwargs['message_id']) == (-100500, 123, 77)
    assert kwargs['caption'] == f'Comprobante · pedido #{order_id} · total 83.000 COP'  # Not the customer's text.
    [(stored_order, kind, unique, forwarded)] = receipts(env.path)
    assert (stored_order, kind, unique) == (order_id, 'foto', 'ul') and forwarded is not None


def test_without_restaurant_chat_receipt_is_only_registered(env):
    env.order()
    update, reply_text = telegram_update()
    ctx = context(env, chat=None)
    asyncio.run(handle_attachment(update, ctx))
    ctx.bot.copy_message.assert_not_awaited()
    assert receipts(env.path)[0][3] is None and 'Recibimos tu comprobante' in reply_text.await_args.args[0]


def test_failed_copy_keeps_receipt_unforwarded(env):
    env.order()
    update, reply_text = telegram_update()
    asyncio.run(handle_attachment(update, context(env, copy=AsyncMock(side_effect=TelegramError('sin red')))))
    assert receipts(env.path)[0][3] is None and 'Recibimos tu comprobante' in reply_text.await_args.args[0]


@pytest.mark.parametrize('mime, accepted', [('application/pdf', True), ('image/png', True),
                                            ('application/zip', False), (None, False)])
def test_documents_accept_only_images_and_pdf(env, mime, accepted):
    env.order()
    document = SimpleNamespace(file_id='doc', file_unique_id='ud', mime_type=mime)
    update, reply_text = telegram_update(photo=False, document=document)
    asyncio.run(handle_attachment(update, context(env)))
    assert (len(receipts(env.path)) == 1) == accepted
    if not accepted:
        assert reply_text.await_args.args[0] == ATTACHMENT_REPLY


def test_caption_with_order_number(env):
    first, _ = env.order()
    env.order(text='1 pollo entero')
    update, _ = telegram_update(caption=f'pedido #{first}')
    asyncio.run(handle_attachment(update, context(env)))
    assert receipts(env.path)[0][0] == first


def test_without_unpaid_order_explains(env):
    update, reply_text = telegram_update()
    asyncio.run(handle_attachment(update, context(env)))
    assert reply_text.await_args.args[0] == NO_ORDER_REPLY and receipts(env.path) == []


def test_duplicate_photo_answer(env):
    order_id, _ = env.order()
    for _ in range(2):
        update, reply_text = telegram_update()
        asyncio.run(handle_attachment(update, context(env)))
    assert reply_text.await_args.args[0] == f'📎 Ya teníamos este comprobante para el pedido #{order_id}.'


@pytest.mark.parametrize('chat_type, is_bot', [('group', False), ('private', True)])
def test_group_or_bot_photos_are_ignored(env, chat_type, is_bot):
    env.order()
    update, reply_text = telegram_update(chat_type=chat_type, is_bot=is_bot)
    asyncio.run(handle_attachment(update, context(env)))
    reply_text.assert_not_awaited()
    assert receipts(env.path) == []


def test_transfer_confirmation_invites_receipt_and_cash_does_not(env):
    _, transfer = env.order(payment='transferencia')
    _, cash = env.order(sender=9, payment='efectivo')
    assert RECEIPT_HINT in transfer.text and RECEIPT_HINT not in cash.text


@pytest.mark.parametrize('value, expected', [('', None), ('  ', None), ('abc', None), ('0', None),
                                             ('-1001234567890', -1001234567890), (' 4242 ', 4242), ('1' * 20, None)])
def test_receipts_chat_id_parsing(value, expected):
    assert receipts_chat_id(value) == expected


def test_application_keeps_receipts_chat(env):
    app = build_application('123456:placeholder', env.path, receipts_chat=-42)
    assert app.bot_data['receipts_chat'] == -42


# --- Migración ---------------------------------------------------------------------------------------------------

def test_v3_database_migrates_to_v4_with_backup_and_keeps_data(env):
    order_id, _ = env.order()
    with sqlite3.connect(env.path) as db:  # Rebuild a v3 file: same data, no receipts table.
        db.execute('DROP TABLE payment_receipts')
        db.execute('PRAGMA user_version = 3')
    initialize(env.path)
    with sqlite3.connect(env.path) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (5,)
        assert db.execute('SELECT count(*) FROM payment_receipts').fetchone() == (0,)
        assert db.execute('SELECT id FROM orders').fetchall() == [(order_id,)]
    backups = list(env.path.parent.glob(f'{env.path.name}.*.bak'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute('PRAGMA user_version').fetchone() == (3,)


def test_new_database_is_v4_with_receipts_table(tmp_path):
    path = tmp_path / 'new.sqlite3'
    initialize(path)
    with sqlite3.connect(path) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (5,)
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'payment_receipts'").fetchone()


# --- Panel -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('forwarded', [True, False])
def test_panel_shows_receipt_on_card_and_detail(env, monkeypatch, forwarded):
    order_id, _ = env.order()
    receipt = env.tools().attach_receipt('f', 'u', 'foto')
    if forwarded:
        env.tools().receipt_forwarded(receipt['receipt_id'])
    monkeypatch.setenv('RECEIPTS_DB', str(env.path))
    app = AppTest.from_string('''
import os
from time import monotonic
from dashboard.ui import alert_settings
from dashboard.views.orders import orders, preserve_order_filters
alert_settings()
preserve_order_filters('Pedidos')
orders(os.environ['RECEIPTS_DB'], 'Pedidos', expiry=monotonic() + 3600)
''', default_timeout=30).run()
    assert any('📎 Comprobante recibido' in c.value for c in app.caption)
    next(b for b in app.button if b.key == f'open-{order_id}').click().run()
    assert not app.exception
    detail = [t.value for t in app.text if t.value.startswith('📎 Comprobante (foto)')]
    assert len(detail) == 1
    assert ('reenviado al chat del restaurante' in detail[0]) == forwarded
    assert ('POLLOSMART_RECEIPTS_CHAT_ID' in detail[0]) != forwarded
