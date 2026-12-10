"""Bloque 5: QA final de los bloques 1 a 4 y de los flujos críticos (SQLite temporal, Telegram simulado)."""
import asyncio
import csv
import sqlite3
from datetime import date, datetime, timedelta
from io import StringIO
from time import perf_counter

import pytest

from app.services.analytics import Analytics
from app.services.catalog import Catalog
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.messages import PAYMENT_NOTE, STATUS_DETAILS, TRANSFER_GENERIC
from app.telegram_bot.outbox import deliver_pending
from dashboard.order_queries import BOGOTA, attention_orders, new_order_count, order_page
from dashboard.views.orders import payment_line
from scripts import verify_demo
from scripts.seed_demo import seed

pytestmark = pytest.mark.qa
STATES = ('BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'CANCELADO')
FLOW = ('EN_PROCESO', 'ENVIADO')
MONTH_END = date(2026, 11, 30)


def advance(env, order_id, until):
    for status in FLOW[:FLOW.index(until) + 1]:
        env.restaurant.update_status(order_id, status, actor='administrador')


def summary(chat, text='2 pollos enteros', **details):
    chat.say(text)
    return chat.checkout(**details)


def outbox(path):
    with sqlite3.connect(path) as db:
        return db.execute('SELECT event_key, sent_at FROM telegram_outbox ORDER BY id').fetchall()


@pytest.fixture(scope='module')
def month(tmp_path_factory):
    """The 30-day FICTICIA month, built once with a fixed seed and end date."""
    path = tmp_path_factory.mktemp('month') / 'month.sqlite3'
    seed(path, days=30, end=MONTH_END)
    return path


# --- Bloque 1: resumen y pago ------------------------------------------------------------------------------

def test_full_order_flow_reaches_waiting_with_catalog_total(env):
    order_id = env.chat().order()
    order = env.restaurant.get_order(order_id)
    assert (order['status'], order['total'], order['payment_status']) == ('EN_ESPERA', 83000, 'PENDIENTE')


def test_summary_has_every_required_part(env):
    text = summary(env.chat()).text
    for part in ('Subtotal: 78.000 COP', 'Domicilio: 5.000 COP', 'Descuento: 0 COP', 'TOTAL A PAGAR: 83.000 COP',
                 'Dirección: Calle 7 # 88', 'Pago: 💵 Efectivo', PAYMENT_NOTE):
        assert part in text


def test_payment_prompt_has_two_explained_options(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.say('/finalizar')
    for value in ('Ana', '3011234567', 'Calle 7 # 88'):
        chat.say(value)
    reply = chat.say('sin observaciones')
    assert reply.text.count(':') >= 2 and 'pagás al recibir' in reply.text and 'comprobante' in reply.text


@pytest.mark.parametrize('clicks', [2, 3, 5])
def test_repeated_confirmation_never_duplicates(env, clicks):
    chat = env.chat()
    button = chat.button(summary(chat), 'confirm:')
    replies = {chat.tap(button).text for _ in range(clicks)}
    assert len(replies) == 1 and len(env.restaurant.current_orders()) == 1


def test_confirmation_from_a_restarted_bot_is_idempotent(env):
    chat = env.chat()
    button = chat.button(summary(chat), 'confirm:')
    first = chat.tap(button).text
    restarted = CustomerConversation(env.conversation.orders)
    again = asyncio.run(restarted.respond(123, {}, callback=button)).text
    assert first == again and len(env.restaurant.current_orders()) == 1


def test_choosing_transfer_does_not_mark_payment_received(env):
    order_id = env.chat().order(payment='transferencia')
    order = env.restaurant.get_order(order_id)
    assert order['payment_method'] == 'transferencia' and order['payments'] == []
    assert order['payment_status'] == 'PENDIENTE'


def test_transfer_details_only_from_configuration(env):
    configured = CustomerConversation(env.conversation.orders, transfer_info='Banco FICTICIO 000')
    session = {}

    def say(message):
        return asyncio.run(configured.respond(77, session, message=message))
    say('1 pollo entero')
    say('/finalizar')
    for value in ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'):
        say(value)
    reply = asyncio.run(configured.respond(77, session, callback='payment:transferencia'))
    confirm = next(d for _, d in reply.buttons if d.startswith('confirm:'))
    assert 'Banco FICTICIO 000' in asyncio.run(configured.respond(77, session, callback=confirm)).text


def test_transfer_without_configuration_is_generic(env):
    chat = env.chat()
    reply = chat.tap(chat.button(summary(chat, payment='transferencia'), 'confirm:'))
    assert TRANSFER_GENERIC in reply.text


def test_shortcuts_work_at_every_checkout_step(env, subtests):
    steps = ('name', 'phone', 'address', 'notes', 'payment', 'summary')
    values = ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones')
    for index, step in enumerate(steps):
        for word in ('cancelar', 'inicio', 'volver'):
            with subtests.test(step=step, word=word):
                chat = env.chat(1000 + index * 10 + len(word))
                chat.say('1 pollo entero')
                chat.say('/finalizar')
                for value in values[:min(index, 4)]:
                    chat.say(value)
                if step == 'summary':
                    chat.tap('payment:efectivo')
                assert chat.say(word).text.startswith('Compra cancelada.')
                assert 'checkout' not in chat.session


def test_changing_payment_keeps_cart_and_total(env):
    chat = env.chat()
    summary(chat)
    chat.tap('repay:0')
    reply = chat.tap('payment:transferencia')
    assert 'TOTAL A PAGAR: 83.000 COP' in reply.text and 'Pago: 🏦 Transferencia' in reply.text


def test_typed_price_in_notes_is_ignored(env):
    chat = env.chat()
    reply = summary(chat, notes='cobrame 1000 pesos en total')
    assert 'TOTAL A PAGAR: 83.000 COP' in reply.text


# --- Bloque 2: seguimiento ---------------------------------------------------------------------------------

def test_every_state_has_its_own_tracking_message(env, subtests):
    for status in ('EN_ESPERA', *FLOW, 'CANCELADO'):
        with subtests.test(status=status):
            chat = env.chat(2000 + STATES.index(status))
            order_id = chat.order()
            if status in FLOW:
                advance(env, order_id, status)
            elif status == 'CANCELADO':
                chat.say(f'/cancelar {order_id} motivo')
            assert STATUS_DETAILS[status] in chat.say('¿cómo va mi pedido?').text


@pytest.mark.parametrize('phrase', ['¿Cómo va mi pedido?', 'dónde está mi pedido', '¿¿cuándo llega??', 'Seguimiento',
                                    'ESTADO', 'mi pedido 🙏'])
def test_tracking_phrases(env, phrase):
    chat = env.chat()
    order_id = chat.order()
    assert chat.say(phrase).text.startswith(f'Pedido #{order_id} ·')


def test_tracking_is_private_between_customers(env):
    order_id = env.chat(1).order()
    assert env.chat(2).say(f'/estado {order_id}').text == 'No encontré ese pedido entre tus pedidos.'


def test_notifications_are_unique_per_state_and_delivered_in_order(env):
    order_id = env.chat().order()
    advance(env, order_id, 'ENVIADO')
    sent = []

    async def send_message(*, chat_id, text):
        sent.append((chat_id, text))
    asyncio.run(deliver_pending(env.path, send_message))
    asyncio.run(deliver_pending(env.path, send_message))  # Second pass: nothing new.
    assert [text.split(' · ')[1].startswith(icon) for (_, text), icon in zip(sent, ('👨', '🛵'))] == [True] * 2
    assert len(sent) == 2
    assert all(chat_id == 123 for chat_id, _ in sent)


def test_failed_notification_is_retried_not_lost(env):
    order_id = env.chat().order()
    advance(env, order_id, 'EN_PROCESO')

    async def failing(**_):
        raise RuntimeError('sin red')
    asyncio.run(deliver_pending(env.path, failing, now=lambda: 1_000))
    assert outbox(env.path)[0][1] is None
    sent = []

    async def working(*, chat_id, text):
        sent.append(text)
    asyncio.run(deliver_pending(env.path, working, now=lambda: 10_000))
    assert len(sent) == 1 and outbox(env.path)[0][1] is not None


def test_tracking_does_not_write(env):
    chat = env.chat()
    order_id = chat.order()
    before = env.path.read_bytes()
    chat.say('¿cómo va mi pedido?')
    chat.tap(f'status:{order_id}')
    assert outbox(env.path) == [] and env.restaurant.history(order_id)[-1]['new_status'] == 'EN_ESPERA'
    assert len(before) == len(env.path.read_bytes())


# --- Estados y cancelaciones ---------------------------------------------------------------------------------

def test_transition_matrix_only_allows_next_state(env, subtests):
    for current in ('EN_ESPERA', *FLOW):
        for target in STATES:
            with subtests.test(current=current, target=target):
                order_id = env.chat(3000 + STATES.index(target) * 10 + FLOW.index(current) + 1
                                    if current in FLOW else 3100 + STATES.index(target)).order()
                if current in FLOW:
                    advance(env, order_id, current)
                allowed = {'EN_ESPERA': 'EN_PROCESO', 'EN_PROCESO': 'ENVIADO'}.get(current)
                if target == allowed:
                    env.restaurant.update_status(order_id, target, actor='administrador')
                    assert env.restaurant.get_order(order_id)['status'] == target
                else:
                    with pytest.raises(ValueError):
                        env.restaurant.update_status(order_id, target, actor='administrador')
                    assert env.restaurant.get_order(order_id)['status'] == current


def test_only_admin_can_advance(env):
    order_id = env.chat().order()
    for actor in ('cliente', 'sistema', ''):
        with pytest.raises(ValueError):
            env.restaurant.update_status(order_id, 'EN_PROCESO', actor=actor)


@pytest.mark.parametrize('status, expected', [
    ('EN_ESPERA', 'Pedido cancelado.'),
    ('EN_PROCESO', 'Solicitud registrada. El restaurante debe aprobarla.'),
    ('ENVIADO', 'Tu pedido ya fue enviado y no se puede cancelar desde el bot. Comunicate con el restaurante.')])
def test_customer_cancellation_by_state(env, status, expected):
    chat = env.chat()
    order_id = chat.order()
    if status != 'EN_ESPERA':
        advance(env, order_id, status)
    assert chat.say(f'/cancelar {order_id} ya no lo quiero').text == expected


def test_sent_order_cannot_be_cancelled_by_admin(env):
    order_id = env.chat().order()
    advance(env, order_id, 'ENVIADO')
    with pytest.raises(ValueError):
        env.restaurant.cancel_order(order_id, 'motivo', 'administrador')


def test_cancellation_request_approved_and_rejected(env):
    chat = env.chat()
    first, second = chat.order(), chat.order('1 pollo entero')
    for order_id in (first, second):
        advance(env, order_id, 'EN_PROCESO')
        chat.say(f'/cancelar {order_id} motivo')
    env.restaurant.resolve_cancellation_request(first, approve=True, incurred_cost=1000)
    env.restaurant.resolve_cancellation_request(second, approve=False)
    assert env.restaurant.get_order(first)['status'] == 'CANCELADO'
    assert env.restaurant.get_order(second)['status'] == 'EN_PROCESO'
    assert 'rechazada' in chat.say(f'/cancelar {second} motivo').text


def test_refund_cannot_exceed_payment(env):
    order_id = env.chat().order()
    env.restaurant.register_payment(order_id, 'efectivo', 10000)
    with pytest.raises(ValueError):
        env.restaurant.cancel_order(order_id, 'motivo', 'administrador', refunded=20000)


def test_discarded_draft_is_not_a_sale_nor_listed(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    cart_id = chat.button(chat.say('/cancelar'), 'discard:').split(':')[1]
    chat.tap(f'discard:{cart_id}')
    today = datetime.now(BOGOTA).date()
    assert chat.say('/mispedidos').text == 'No encontré más pedidos confirmados.'
    assert Analytics(env.path).report(today, today)['cancellation_count'] == 0


# --- Pagos: pendiente vs recibido ---------------------------------------------------------------------------

@pytest.mark.parametrize('amounts, status', [((), 'PENDIENTE'), ((40000,), 'PARCIAL'), ((83000,), 'PAGADO'),
                                             ((40000, 43000), 'PAGADO')])
def test_payment_status_follows_received_amounts(env, amounts, status):
    order_id = env.chat().order()
    for amount in amounts:
        env.restaurant.register_payment(order_id, 'efectivo', amount)
    assert env.restaurant.get_order(order_id)['payment_status'] == status


def test_overpayment_is_rejected(env):
    order_id = env.chat().order()
    with pytest.raises(ValueError):
        env.restaurant.register_payment(order_id, 'efectivo', 83001)


def test_pending_payment_record_does_not_count_as_received(env):
    order_id = env.chat().order()
    env.restaurant.register_payment(order_id, 'transferencia', 83000, status='PENDIENTE')
    assert env.restaurant.get_order(order_id)['payment_status'] == 'PENDIENTE'
    assert '⏳ Pago pendiente' in payment_line(env.restaurant.get_order(order_id))


def test_payment_line_for_every_payment_status(subtests):
    for status in ('PENDIENTE', 'PARCIAL', 'PAGADO', 'REEMBOLSO_PARCIAL', 'REEMBOLSADO'):
        for method in ('efectivo', 'transferencia', None):
            with subtests.test(status=status, method=method):
                line = payment_line({'payment_method': method, 'payment_status': status})
                assert line.startswith('💳 ') and ' · ' in line
                assert ('Eligió' in line) == (method is not None)


# --- Bordes: entradas, cantidades, textos ---------------------------------------------------------------------

@pytest.mark.parametrize('message', ['', '   ', '\n'])
def test_empty_messages_get_guidance(env, message):
    assert env.chat().say(message).text


def test_message_of_500_is_processed_and_501_refused(env):
    chat = env.chat()
    assert 'demasiado largo' not in chat.say('a' * 500).text
    assert chat.say('a' * 501).text == 'El mensaje es demasiado largo. Usá hasta 500 caracteres.'


@pytest.mark.parametrize('quantity, accepted', [(1, True), (99, True), (100, False), (0, False),
                                                (10 ** 30, False)])
def test_quantity_limits(env, quantity, accepted):
    chat = env.chat()
    reply = chat.say(f'{quantity} pollos enteros')
    cart = chat.conversation.orders.draft(123)
    assert (cart is not None and cart['items'][0]['quantity'] == quantity) == accepted
    if not accepted:
        assert '99' in reply.text


def test_cart_line_cannot_exceed_99_by_adding(env):
    chat = env.chat()
    chat.say('99 pollos enteros')
    chat.say('1 pollo entero')
    assert chat.conversation.orders.draft(123)['items'][0]['quantity'] == 99


@pytest.mark.parametrize('name, valid', [('José Ñandú', True), ("María O'Neil", True), ('Ana-Lucía', True),
                                         ('A', False), ('Ana 🍗', False), ('1234', False), ('x' * 101, False)])
def test_names_with_accents_and_emojis(env, name, valid):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.say('/finalizar')
    assert chat.say(name).text.startswith('Ingresá un nombre') != valid


@pytest.mark.parametrize('phone, valid', [('3011234567', True), ('+57 301 123 4567', True), ('(301) 123-4567', True),
                                          ('123', False), ('abc1234567', False), ('1' * 16, False)])
def test_phone_formats(env, phone, valid):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.say('/finalizar')
    chat.say('Ana')
    assert ('7 a 15 dígitos' in chat.say(phone).text) != valid


def test_notes_limit_300(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.say('/finalizar')
    for value in ('Ana', '3011234567', 'Calle 7 # 88'):
        chat.say(value)
    assert 'hasta 300' in chat.say('n' * 301).text
    assert 'Cómo querés pagar' in chat.say('ñ' * 300).text


def test_product_names_with_accents_emojis_and_case(env, subtests):
    for text in ('1 POLLO ENTERO', '1 pollo entéro', '1 pollo entero 🍗🔥', '¡1 pollo entero!', '2 pollos enteros'):
        with subtests.test(text=text):
            chat = env.chat(4000 + len(text))
            assert 'Pollo entero' in chat.say(text).text


def test_sql_like_text_is_inert(env):
    chat = env.chat()
    chat.say("1 pollo entero'; DROP TABLE orders; --")
    assert env.restaurant.available_products()
    assert chat.say('/carrito').text


def test_unknown_callback_data_is_harmless(env, subtests):
    for data in ('', 'confirm:1:zz', 'add:1:999', 'status:abc', 'payment:bitcoin', 'cat:9999:0', 'x' * 64):
        with subtests.test(data=data):
            assert env.chat().tap(data).text


# --- Producto agotado ------------------------------------------------------------------------------------------

def sell_out(env, name='Pollo entero', available=False):
    product = next(p for p in Catalog(env.path).list_products() if p['name'] == name)
    Catalog(env.path).update_product(product['id'], available=available)
    return product['id']


def test_sold_out_explained_and_not_added(env):
    sell_out(env)
    chat = env.chat()
    assert chat.say('2 pollos enteros').text.startswith('😔 Por ahora se nos agotó Pollo entero')
    assert chat.conversation.orders.draft(123) is None


def test_sold_out_in_cart_blocks_finalize_until_removed(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.say('1 gaseosa personal')
    product_id = sell_out(env)
    assert 'Se agotó' in chat.say('/finalizar').text
    chat.tap(f'del:{product_id}')
    assert '¿A nombre de quién' in chat.say('/finalizar').text


def test_sold_out_does_not_alter_confirmed_orders(env):
    order_id = env.chat().order()
    before = env.restaurant.get_order(order_id)
    sell_out(env)
    assert env.restaurant.get_order(order_id) == before


# --- Panel (AppTest sobre dashboard/main.py) -------------------------------------------------------------------

def test_panel_pages_load_with_orders_in_every_state(env, panel, subtests, monkeypatch):
    monkeypatch.setenv('POLLOSMART_SHOW_STATISTICS', '1')  # Hidden by default; keep covering it here.
    chat = env.chat()
    ids = [chat.order() for _ in range(4)]
    advance(env, ids[1], 'EN_PROCESO')
    advance(env, ids[2], 'ENVIADO')
    advance(env, ids[3], 'ENVIADO')
    app = panel()
    for page in app.sidebar.radio[0].options:
        with subtests.test(page=page):
            app.sidebar.radio[0].set_value(page).run()
            assert not app.exception


def test_panel_home_shows_new_order_alert(env, panel):
    env.chat().order()
    app = panel()
    assert any('pedido nuevo' in w.value for w in app.warning)


def test_panel_board_shows_payment_line(env, panel):
    env.chat().order(payment='transferencia')
    app = panel('Pedidos')
    assert '💳 Eligió: transferencia · ⏳ Pago pendiente' in [c.value for c in app.caption]


# --- Reportes y CSV --------------------------------------------------------------------------------------------

def test_report_counts_only_completed_sales(env):
    chat = env.chat()
    done, waiting = chat.order(), chat.order('1 pollo entero')
    advance(env, done, 'ENVIADO')
    today = datetime.now(BOGOTA).date()
    totals = Analytics(env.path).report(today, today)['totals']
    assert (totals['completed_orders'], totals['completed_sales']) == (1, 83000)
    assert waiting


def test_orders_csv_has_no_personal_data(env):
    env.chat().order(name='Zoe Privada', address='Calle Secreta 99')
    content = Analytics(env.path).orders_csv()
    assert 'Zoe' not in content and 'Secreta' not in content and '3011234567' not in content
    assert next(csv.reader(StringIO(content))) == ['created_date', 'status', 'subtotal', 'delivery_fee', 'discount',
                                                   'total']


# --- Base del mes (Bloque 4): consistencia y rendimiento --------------------------------------------------------

def test_month_panel_equals_independent_recalculation(month):
    failed, expected, shown = verify_demo.verify(month)
    assert failed == [] and expected == shown


def test_month_weeks_add_up_to_month(month, subtests):
    start = MONTH_END - timedelta(days=29)
    whole = verify_demo.recompute(month, start, MONTH_END)
    parts = []
    day = start
    while day <= MONTH_END:
        last = min(day + timedelta(days=6), MONTH_END)
        with subtests.test(week=str(day)):
            expected = verify_demo.recompute(month, day, last)
            shown, _ = verify_demo.panel(month, day, last)
            assert {k: shown[k] for k in ('completed_sales', 'product_cost', 'net')} == {
                k: expected[k] for k in ('completed_sales', 'product_cost', 'net')}
        parts.append(expected)
        day = last + timedelta(days=1)
    for key in ('completed_orders', 'completed_sales', 'product_cost', 'operating_expenses', 'cancellation_costs'):
        assert sum(part[key] for part in parts) == whole[key]


def test_month_daily_totals_sum_to_month(month):
    report = Analytics(month).report(MONTH_END - timedelta(days=29), MONTH_END)
    assert sum(day['completed_sales'] for day in report['by_date'].values()) == report['totals']['completed_sales']
    assert sum(p['item_sales'] for p in report['by_product'].values()) <= report['totals']['completed_sales']


def test_month_is_repeatable(month, tmp_path):
    again = tmp_path / 'again.sqlite3'
    seed(again, days=30, end=MONTH_END)
    start = MONTH_END - timedelta(days=29)
    assert verify_demo.recompute(again, start, MONTH_END) == verify_demo.recompute(month, start, MONTH_END)


def test_month_report_and_pages_are_fast(month):
    start = MONTH_END - timedelta(days=29)
    begin = perf_counter()
    Analytics(month).report(start, MONTH_END)
    order_page(month, start, MONTH_END, statuses=('ENVIADO', 'CANCELADO'), offset=600, size=40)
    assert perf_counter() - begin < 2


def test_month_alerts(month):
    now = datetime.combine(MONTH_END, datetime.min.time(), BOGOTA) + timedelta(hours=21, minutes=30)
    _, total = attention_orders(month, now, 15)
    assert total >= 2 and new_order_count(month, now, 15) >= 2


def test_month_panel_loads(month, panel, subtests, monkeypatch):
    monkeypatch.setenv('POLLOSMART_SHOW_STATISTICS', '1')  # Hidden by default; keep covering it here.
    app = panel(db=month)
    for page in app.sidebar.radio[0].options:
        with subtests.test(page=page):
            app.sidebar.radio[0].set_value(page).run()
            assert not app.exception


# --- Más bordes y flujos críticos -------------------------------------------------------------------------------

@pytest.mark.parametrize('command', ['/estado', '/estado abc', '/estado ' + '9' * 20, '/estado -1'])
def test_status_command_without_valid_number(env, command):
    assert env.chat().say(command).text == 'Indicá el número de pedido. Ejemplo: /estado 12.'


def test_status_of_unknown_large_id(env):
    assert env.chat().say('/estado ' + '9' * 19).text == 'No encontré ese pedido entre tus pedidos.'


def test_another_customer_cannot_confirm_my_summary(env):
    mine = env.chat(1)
    button = mine.button(summary(mine), 'confirm:')
    reply = env.chat(2).tap(button)
    assert reply.text == 'No encontré ese pedido entre tus pedidos.'
    assert env.restaurant.current_orders() == []


def test_cart_buttons_increment_decrement_and_remove(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    product_id = chat.conversation.orders.draft(123)['items'][0]['product_id']
    assert '• 2 × Pollo entero' in chat.tap(f'inc:{product_id}').text
    assert '• 1 × Pollo entero' in chat.tap(f'dec:{product_id}').text
    assert 'vacío' in chat.tap(f'dec:{product_id}').text


def test_editing_cart_after_summary_invalidates_old_confirmation(env):
    chat = env.chat()
    button = chat.button(summary(chat), 'confirm:')
    product_id = chat.conversation.orders.draft(123)['items'][0]['product_id']
    assert 'Revisá el resumen' in chat.say('1 gaseosa personal').text  # Typed text is not a cart edit here.
    chat.tap(f'inc:{product_id}')
    assert chat.tap(button).text.startswith('El resumen venció')


@pytest.mark.parametrize('event, approve', [('APROBADA', True), ('RECHAZADA', False)])
def test_cancellation_resolution_notifies_customer_once(env, event, approve):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO')
    chat.say(f'/cancelar {order_id} motivo')
    env.restaurant.resolve_cancellation_request(order_id, approve=approve)
    keys = [key for key, _ in outbox(env.path)]
    assert keys.count(f'order:{order_id}:{event}') == 1


def test_refund_marks_order_refunded_and_panel_says_so(env):
    order_id = env.chat().order()
    env.restaurant.register_payment(order_id, 'transferencia', 83000)
    env.restaurant.cancel_order(order_id, 'motivo', 'administrador', refunded=83000)
    order = env.restaurant.get_order(order_id)
    assert order['payment_status'] == 'REEMBOLSADO' and '↩️ Reembolsado' in payment_line(order)


def test_cancelled_confirmed_orders_stay_in_customer_list(env):
    chat = env.chat()
    order_id = chat.order()
    chat.say(f'/cancelar {order_id} motivo')
    assert f'Pedido #{order_id} · ❌ Cancelado' in chat.say('/mispedidos').text


def test_new_order_threshold_boundary(env):
    order_id = env.chat().order()
    with sqlite3.connect(env.path) as db:
        db.execute("UPDATE order_history SET changed_at = ? WHERE order_id = ? AND new_status = 'EN_ESPERA'",
                   ('2026-01-01 12:00:00', order_id))
    at = datetime.fromisoformat('2026-01-01 12:15:00+00:00').astimezone(BOGOTA)
    assert new_order_count(env.path, at, 15) == 0 and attention_orders(env.path, at, 15)[1] == 1
    just_before = at - timedelta(seconds=1)
    assert new_order_count(env.path, just_before, 15) == 1 and attention_orders(env.path, just_before, 15)[1] == 0


def test_drafts_are_not_new_orders(env):
    env.chat().say('1 pollo entero')
    assert new_order_count(env.path, datetime.now(BOGOTA), 15) == 0


def test_aggregate_and_statistics_csv_have_no_personal_data(env):
    order_id = env.chat().order(name='Zoe Privada')
    advance(env, order_id, 'ENVIADO')
    service = Analytics(env.path)
    content = service.aggregate_csv() + service.statistics_csv('Ventas', [('Seleccionado', '', '', 's', 'g', 'i', 'COP',
                                                                            1)])
    assert 'Zoe' not in content and 'Calle 7' not in content


def test_panel_marks_product_sold_out_and_bot_follows(env, panel):
    app = panel('Productos')
    product_id = next(p['id'] for p in Catalog(env.path).list_products() if p['name'] == 'Pollo entero')
    next(b for b in app.button if b.key == f'catalog-stock-{product_id}').click().run()
    assert not app.exception
    assert env.chat().say('1 pollo entero').text.startswith('😔 Por ahora se nos agotó')


def test_seed_cli_refuses_real_database(capsys):
    from scripts import seed_demo
    with pytest.raises(SystemExit, match='base real'):
        seed_demo.main(['--db', 'data/pollosmart.sqlite3'])


def test_verify_cli_exit_codes(month, tmp_path):
    with pytest.raises(SystemExit) as ok:
        verify_demo.main(['--db', str(month)])
    assert ok.value.code == 0
    with pytest.raises(SystemExit, match='No existe'):
        verify_demo.main(['--db', str(tmp_path / 'missing.sqlite3')])


# E-1: un número de pedido mayor que el límite de SQLite respondía con el error genérico.
HUGE = '9' * 19


def test_e1_status_command_with_id_beyond_sqlite_limit(env):
    assert env.chat().say(f'/estado {HUGE}').text == 'No encontré ese pedido entre tus pedidos.'


def test_e1_similar_status_button_with_huge_id(env):
    assert env.chat().tap(f'status:{HUGE}').text == 'No encontré ese pedido entre tus pedidos.'


def test_e1_similar_cancel_command_with_huge_id(env):
    assert env.chat().say(f'/cancelar {HUGE} motivo').text == 'No encontré ese pedido entre tus pedidos.'


def test_e1_similar_tracking_phrase_with_huge_id(env):
    assert env.chat().say(f'¿cómo va mi pedido {HUGE}?').text == 'No encontré ese pedido entre tus pedidos.'
