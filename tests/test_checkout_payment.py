"""Bloque 1: resumen y pago claros. SQLite temporal, sin Telegram ni proveedor de IA."""
import asyncio

import pytest

from app.database.sqlite import initialize
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.messages import PAYMENT_NOTE, TRANSFER_GENERIC

TRANSFER = 'Banco Ficticio · Cuenta de ahorros 000-FICTICIA · Titular: Restaurante de prueba'


class Chat:
    def __init__(self, conversation, sender=123):
        self.conversation, self.sender, self.session = conversation, sender, {}

    def say(self, message):
        return asyncio.run(self.conversation.respond(self.sender, self.session, message=message))

    def tap(self, data):
        return asyncio.run(self.conversation.respond(self.sender, self.session, callback=data))

    def to_payment(self, order='2 pollos enteros'):
        self.say(order)
        self.say('/finalizar')
        for value in ('Ana', '3011234567', 'Calle 7 # 88'):
            self.say(value)
        return self.say('sin observaciones')

    def to_summary(self, payment='efectivo'):
        self.to_payment()
        return self.tap(f'payment:{payment}')


def data(reply, prefix):
    return next(value for _, value in reply.buttons if value.startswith(prefix))


@pytest.fixture
def make(tmp_path):
    path = tmp_path / 'checkout.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)

    def build(transfer_info=None):
        return restaurant, Chat(CustomerConversation(CustomerOrders(restaurant, 5000), transfer_info=transfer_info))
    return build


def test_payment_step_explains_each_option_and_that_nothing_is_charged(make):
    _, chat = make()
    reply = chat.to_payment()
    assert 'Efectivo: pagás al recibir.' in reply.text
    assert 'Transferencia: te damos los datos y enviás el comprobante.' in reply.text
    assert PAYMENT_NOTE in reply.text
    assert [label for label, _ in reply.buttons] == ['💵 Pagar en efectivo', '🏦 Pagar por transferencia',
                                                     '❌ Cancelar compra']


def test_summary_lists_products_amounts_address_and_method(make):
    _, chat = make()
    text = chat.to_summary().text
    for expected in ('• 2 × Pollo entero (39.000 COP c/u)', 'Subtotal: 78.000 COP', 'Domicilio: 5.000 COP',
                     'Descuento: 0 COP', '💰 TOTAL A PAGAR: 83.000 COP', 'Dirección: Calle 7 # 88',
                     'Pago: 💵 Efectivo: pagás al recibir.', PAYMENT_NOTE):
        assert expected in text
    assert [label for label, _ in chat.tap('payment:efectivo').buttons] == []  # Old button: no double step.


def test_summary_buttons_confirm_change_cancel(make):
    _, chat = make()
    labels = [label for label, _ in chat.to_summary().buttons]
    assert labels == ['✅ Confirmar pedido', '✏️ Cambiar', '❌ Cancelar']


def test_total_comes_from_catalog_not_from_customer_text(make):
    restaurant, chat = make()
    chat.say('2 pollos enteros')
    chat.say('/finalizar')
    for value in ('Ana', '3011234567', 'Calle 7 # 88', 'total 1000 pesos, precio 1 COP'):
        chat.say(value)
    summary = chat.tap('payment:efectivo')
    assert 'TOTAL A PAGAR: 83.000 COP' in summary.text
    order = restaurant.get_order(int(data(summary, 'confirm:').split(':')[1]))
    chat.tap(data(summary, 'confirm:'))
    order = restaurant.get_order(order['id'])
    assert order['total'] == 83000 and order['payments'] == [] and order['payment_status'] == 'PENDIENTE'


def test_double_confirmation_creates_one_order_and_same_text(make):
    restaurant, chat = make()
    button = data(chat.to_summary(), 'confirm:')
    first, second = chat.tap(button), chat.tap(button)
    assert first.text == second.text and first.text.startswith('✅ ¡Listo! Recibimos tu pedido #1.')
    assert [o['id'] for o in restaurant.current_orders()] == [1]
    assert [h['new_status'] for h in restaurant.history(1)] == ['BORRADOR', 'EN_ESPERA']


def test_cash_confirmation_says_pay_on_delivery_and_not_paid_yet(make):
    restaurant, chat = make(TRANSFER)
    reply = chat.tap(data(chat.to_summary('efectivo'), 'confirm:'))
    assert '💵 Pagás 83.000 COP en efectivo al recibir.' in reply.text and PAYMENT_NOTE in reply.text
    assert TRANSFER not in reply.text
    assert restaurant.get_order(1)['payment_status'] == 'PENDIENTE'


def test_transfer_confirmation_uses_configured_details(make):
    _, chat = make(f'  {TRANSFER}\n ')
    reply = chat.tap(data(chat.to_summary('transferencia'), 'confirm:'))
    assert f'Datos para transferir: {TRANSFER}' in reply.text
    assert 'Total a transferir: 83.000 COP.' in reply.text and PAYMENT_NOTE in reply.text


@pytest.mark.parametrize('configured', [None, '', '   ', 123])
def test_transfer_without_configuration_uses_generic_text(make, configured):
    _, chat = make(configured)
    reply = chat.tap(data(chat.to_summary('transferencia'), 'confirm:'))
    assert TRANSFER_GENERIC in reply.text and 'Datos para transferir' not in reply.text


def test_transfer_details_are_capped(make):
    _, chat = make('x' * 1000)
    assert chat.conversation.transfer_info == 'x' * 300


def test_change_payment_and_back_to_summary(make):
    restaurant, chat = make()
    chat.to_summary('efectivo')
    menu = chat.tap('change:0')
    assert [label for label, _ in menu.buttons] == ['💳 Método de pago', '🛒 Productos', '📝 Datos de entrega',
                                                    '↩️ Volver al resumen']
    payment = chat.tap('repay:0')
    assert payment.buttons[-1] == ('↩️ Volver al resumen', 'review:0')
    assert 'Pago: 💵 Efectivo' in chat.tap('review:0').text  # Back keeps the previous method.
    chat.tap('repay:0')
    summary = chat.tap('payment:transferencia')
    assert 'Pago: 🏦 Transferencia' in summary.text
    chat.tap(data(summary, 'confirm:'))
    assert restaurant.get_order(1)['payment_method'] == 'transferencia'


def test_typed_payment_while_changing_method(make):
    _, chat = make()
    chat.to_summary('transferencia')
    chat.tap('repay:0')
    assert 'Pago: 💵 Efectivo' in chat.say('Efectivo').text
    chat.tap('repay:0')
    assert 'efectivo o transferencia' in chat.say('tarjeta').text


def test_change_buttons_without_checkout_are_expired(make):
    _, chat = make()
    for button in ('change:0', 'repay:0', 'review:0'):
        assert chat.tap(button).text.startswith('Ese botón ya venció')


@pytest.mark.parametrize('word', ['cancelar', 'inicio', 'volver', 'Volver'])
@pytest.mark.parametrize('step', ['name', 'payment', 'summary', 'repay'])
def test_shortcuts_stop_checkout_at_every_step_and_keep_cart(make, word, step):
    restaurant, chat = make()
    if step == 'name':
        chat.say('2 pollos enteros')
        chat.say('/finalizar')
    elif step == 'payment':
        chat.to_payment()
    else:
        chat.to_summary()
        if step == 'repay':
            chat.tap('repay:0')
    reply = chat.say(word)
    assert reply.text.startswith('Compra cancelada. Tu carrito sigue guardado.')
    assert 'checkout' not in chat.session
    assert restaurant.get_order(1)['status'] == 'BORRADOR'
    assert chat.tap('payment:efectivo').text.startswith('Ese botón ya venció')


@pytest.mark.parametrize('button', ['stop:0', 'home:0', 'cart:0'])
def test_cancel_buttons_from_summary_do_not_confirm(make, button):
    restaurant, chat = make()
    confirm = data(chat.to_summary(), 'confirm:')
    chat.tap(button)
    assert 'checkout' not in chat.session
    assert chat.tap(confirm).text.startswith('El resumen venció')
    assert restaurant.get_order(1)['status'] == 'BORRADOR'


def test_edit_delivery_data_restarts_questions(make):
    _, chat = make()
    summary = chat.to_summary()
    menu = chat.tap('change:0')
    assert '¿A nombre de quién' in chat.tap(data(menu, 'checkout:')).text
    assert chat.tap(data(summary, 'confirm:')).text.startswith('El resumen venció')
