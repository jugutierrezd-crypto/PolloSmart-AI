"""QA del bot: cantidades límite, botones manipulados, doble confirmación y cancelaciones (34 pruebas)."""
import pytest

from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.telegram_bot.conversations import CustomerConversation

pytestmark = pytest.mark.qa
ADMIN = 'administrador'


def advance(env, order_id, *statuses):
    for status in statuses:
        env.restaurant.update_status(order_id, status, actor=ADMIN)


# --- Cantidades límite y botones manipulados (12) ---

@pytest.mark.parametrize('message, line', [('1 pollo entero', '• 1 × Pollo entero'),
                                           ('99 pollos enteros', '• 99 × Pollo entero')])
def test_quantity_limits_are_accepted(env, message, line):
    assert line in env.chat().say(message).text


@pytest.mark.parametrize('message', ['0 pollos enteros', '100 pollos enteros'])
def test_quantities_out_of_range_explain_the_limit(env, message):
    assert 'entre 1 y 99' in env.chat().say(message).text


def test_change_to_zero_explains_the_limit(env):
    chat = env.chat()
    chat.say('2 pollos enteros')
    assert 'entre 1 y 99' in chat.say('cambiar a 0 pollos enteros').text


def test_plus_button_stops_at_99(env):
    chat = env.chat()
    chat.say('99 pollos enteros')
    assert 'entre 1 y 99' in chat.tap('inc:1').text
    assert '• 99 × Pollo entero' in chat.say('/carrito').text


def test_adding_beyond_99_units_is_rejected(env):
    chat = env.chat()
    chat.tap('add:1:99')
    assert 'hasta 99 unidades' in chat.tap('add:1:1').text


@pytest.mark.parametrize('data', ['add:999:1', 'add:1:abc', 'confirm:1:zzz', 'cat:99999:0'])
def test_tampered_buttons_are_rejected_safely(env, data):
    text = env.chat().tap(data).text
    assert 'ya no está disponible' in text or 'ya venció' in text


def test_minus_on_product_not_in_cart_shows_cart(env):
    assert env.chat().tap('dec:5').text.startswith('🛒 Tu carrito está vacío.')


# --- Doble confirmación (10) ---

def summary_button(chat):
    chat.say('2 pollos enteros')
    return chat.button(chat.checkout(), 'confirm:')


def test_double_tap_returns_same_order(env):
    chat = env.chat()
    button = summary_button(chat)
    assert chat.tap(button).text == chat.tap(button).text
    assert len(env.restaurant.list_orders(status='EN_ESPERA')) == 1


def test_confirm_after_restart_returns_same_order(env):
    chat = env.chat()
    button = summary_button(chat)
    first = chat.tap(button).text
    restarted = type(chat)(CustomerConversation(CustomerOrders(env.restaurant, 5000)), 123)
    assert restarted.tap(button).text == first


def test_double_tap_records_one_transition(env):
    chat = env.chat()
    button = summary_button(chat)
    chat.tap(button)
    chat.tap(button)
    assert [h['new_status'] for h in env.restaurant.history(1)] == ['BORRADOR', 'EN_ESPERA']


def test_other_customer_cannot_use_confirm_button(env):
    button = summary_button(env.chat())
    assert env.chat(456).tap(button).text == 'No encontré ese pedido entre tus pedidos.'
    assert env.restaurant.get_order(1)['status'] == 'BORRADOR'


def test_editing_cart_after_summary_expires_confirmation(env):
    chat = env.chat()
    button = summary_button(chat)
    chat.tap('inc:1')
    assert 'resumen venció' in chat.tap(button).text


def test_cancel_purchase_after_summary_expires_confirmation(env):
    chat = env.chat()
    button = summary_button(chat)
    chat.tap('stop:0')
    assert 'resumen venció' in chat.tap(button).text


def test_old_summary_button_expires_after_new_checkout(env):
    chat = env.chat()
    old = summary_button(chat)
    chat.checkout()
    assert 'resumen venció' in chat.tap(old).text


def test_cart_is_empty_after_confirmation(env):
    chat = env.chat()
    chat.order()
    assert chat.say('/carrito').text.startswith('🛒 Tu carrito está vacío.')


def test_new_order_after_confirmation_uses_new_draft(env):
    chat = env.chat()
    first = chat.order()
    assert f'#{first + 1}' in chat.say('/pedido').text


def test_confirmation_fails_if_product_became_unavailable(env):
    chat = env.chat()
    button = summary_button(chat)
    Catalog(env.path).update_product(1, available=False)
    assert 'producto no disponible' in chat.tap(button).text


# --- Cancelación en cada estado (12) ---

def test_discard_draft_from_cancel_menu(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    reply = chat.say('/cancelar')
    assert chat.tap(chat.button(reply, 'discard:')).text == 'Borrador descartado.'
    assert chat.say('/mispedidos').text == 'No encontré más pedidos confirmados.'


def test_cancel_waiting_order(env):
    chat = env.chat()
    order_id = chat.order()
    assert chat.say(f'/cancelar {order_id} Cambié de planes').text == 'Pedido cancelado.'
    assert env.restaurant.get_order(order_id)['status'] == 'CANCELADO'


def test_cancel_in_preparation_creates_request(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO')
    assert chat.say(f'/cancelar {order_id} Tarda mucho').text.startswith('Solicitud registrada.')
    assert env.restaurant.get_order(order_id)['status'] == 'EN_PROCESO'
    assert 'Solicitud de cancelación pendiente.' in chat.say(f'/estado {order_id}').text


def test_repeated_request_with_same_reason_is_idempotent(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO')
    first = chat.say(f'/cancelar {order_id} Tarda mucho').text
    assert chat.say(f'/cancelar {order_id} Tarda mucho').text == first
    assert len(env.restaurant.list_orders(cancellation_pending=True)) == 1


def test_second_request_with_other_reason_is_rejected(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO')
    chat.say(f'/cancelar {order_id} Tarda mucho')
    assert 'otro motivo' in chat.say(f'/cancelar {order_id} Otro motivo').text


def test_cancel_sent_order_creates_special_request(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO', 'ENVIADO')
    assert 'gestión especial' in chat.say(f'/cancelar {order_id} No llegó').text
    assert env.restaurant.get_order(order_id)['status'] == 'ENVIADO'


def test_completed_order_cannot_be_cancelled(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO', 'ENVIADO', 'COMPLETADO')
    assert chat.say(f'/cancelar {order_id} Motivo').text == 'Ese pedido no se puede cancelar directamente.'


def test_cancelling_twice_keeps_order_cancelled(env):
    chat = env.chat()
    order_id = chat.order()
    chat.say(f'/cancelar {order_id} Motivo')
    chat.say(f'/cancelar {order_id} Motivo')
    assert env.restaurant.get_order(order_id)['status'] == 'CANCELADO'


def test_rejected_request_is_reported_on_retry(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO')
    chat.say(f'/cancelar {order_id} Tarda mucho')
    env.restaurant.resolve_cancellation_request(order_id, approve=False)
    assert 'fue rechazada' in chat.say(f'/cancelar {order_id} Tarda mucho').text


def test_approved_request_shows_cancelled_status(env):
    chat = env.chat()
    order_id = chat.order()
    advance(env, order_id, 'EN_PROCESO')
    chat.say(f'/cancelar {order_id} Tarda mucho')
    env.restaurant.resolve_cancellation_request(order_id, approve=True)
    assert '❌ Cancelado' in chat.say('/mispedidos').text


def test_cannot_cancel_other_customers_order(env):
    order_id = env.chat().order()
    assert env.chat(456).say(f'/cancelar {order_id} Motivo').text == 'No encontré ese pedido entre tus pedidos.'
    assert env.restaurant.get_order(order_id)['status'] == 'EN_ESPERA'


def test_natural_cancel_phrase(env):
    chat = env.chat()
    order_id = chat.order()
    assert chat.say(f'cancelar pedido #{order_id} Cambié de planes').text == 'Pedido cancelado.'
