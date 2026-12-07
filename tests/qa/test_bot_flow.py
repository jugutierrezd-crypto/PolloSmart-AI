"""QA del bot: camino normal, entradas inválidas y texto con tildes o emojis (36 pruebas)."""
import pytest

pytestmark = pytest.mark.qa


# --- Camino normal (12) ---

def test_start_greets_with_first_name(env):
    assert env.chat().say('/start', first_name='Ana').text.startswith('¡Hola, Ana! Te damos la bienvenida')


def test_menu_lists_four_categories(env):
    reply = env.chat().say('/menu')
    assert [label for label, _ in reply.buttons[:4]] == ['Pollos', 'Combos', 'Acompañamientos', 'Bebidas']


@pytest.mark.parametrize('index, product, price', [
    (0, 'Pollo entero', '39.000 COP'), (1, 'Combo familiar', '52.000 COP'),
    (2, 'Porción de papas', '7.000 COP'), (3, 'Gaseosa familiar', '9.000 COP')])
def test_each_category_shows_catalog_prices(env, index, product, price):
    assert f'{product}: {price}' in env.chat().tap(f'cat:{index}:0').text


def test_add_button_totals_include_delivery(env):
    assert 'Total: 44.000 COP' in env.chat().tap('add:1:1').text


def test_text_order_totals_come_from_catalog(env):
    reply = env.chat().say('2 pollos enteros')
    assert 'Subtotal: 78.000 COP' in reply.text and 'Total: 83.000 COP' in reply.text


def test_checkout_asks_each_field_in_order(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    assert '¿A nombre de quién' in chat.say('/finalizar').text
    assert chat.say('Ana').text == '¿Cuál es tu número de teléfono?'
    assert '¿Cuál es la dirección' in chat.say('3011234567').text
    assert 'observación' in chat.say('Calle 7 # 88').text
    payment = chat.say('sin observaciones')
    assert ('💵 Pagar en efectivo', 'payment:efectivo') in payment.buttons


def test_summary_shows_details_and_pending_payment(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    summary = chat.checkout(name='Beatriz', payment='transferencia').text
    for expected in ('Nombre: Beatriz', 'Teléfono: 3011234567', 'Dirección: Calle 7 # 88',
                     'Observaciones: Sin observaciones', 'Transferencia: te damos los datos', 'TOTAL A PAGAR: 44.000 COP'):
        assert expected in summary


def test_confirmation_leaves_order_waiting_and_unpaid(env):
    order_id = env.chat().order()
    order = env.restaurant.get_order(order_id)
    assert order['status'] == 'EN_ESPERA' and order['payment_status'] == 'PENDIENTE'


def test_status_and_listing_after_confirmation(env):
    chat = env.chat()
    order_id = chat.order()
    assert chat.say(f'/estado {order_id}').text == (f'Pedido #{order_id} · ⏳ En espera · 83.000 COP\n'
                                                   'Recibimos tu pedido. El restaurante lo va a aceptar en breve.\n'
                                                   'Pago: efectivo · pendiente')
    assert chat.say('/mispedidos').text == f'Pedido #{order_id} · ⏳ En espera · 83.000 COP'


# --- Entradas vacías, inválidas y texto muy largo (14) ---

def start_checkout(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    chat.say('/finalizar')
    return chat


@pytest.mark.parametrize('name', ['1', 'A', 'Ana123', '😀😀'])
def test_invalid_names_are_rejected(env, name):
    chat = start_checkout(env)
    assert 'nombre válido' in chat.say(name).text
    assert chat.session['checkout']['fields'] == []


def test_empty_message_during_checkout_asks_again(env):
    chat = start_checkout(env)
    assert chat.say('   ').text.startswith('Escribí el dato solicitado')
    assert chat.session['checkout']['fields'] == []


@pytest.mark.parametrize('phone', ['123', 'abc', '+57 30a1234567'])
def test_invalid_phones_are_rejected(env, phone):
    chat = start_checkout(env)
    chat.say('Ana')
    assert '7 a 15 dígitos' in chat.say(phone).text


@pytest.mark.parametrize('address', ['ab', '!!!!!!'])
def test_invalid_addresses_are_rejected(env, address):
    chat = start_checkout(env)
    chat.say('Ana')
    chat.say('3011234567')
    assert 'dirección válida' in chat.say(address).text


def test_notes_over_300_characters_are_rejected(env):
    chat = start_checkout(env)
    for value in ('Ana', '3011234567', 'Calle 7 # 88'):
        chat.say(value)
    assert 'hasta 300' in chat.say('x' * 301).text


def test_message_over_500_characters_is_rejected(env):
    assert 'demasiado largo' in env.chat().say('x' * 501).text


def test_message_of_500_characters_is_processed(env):
    assert 'demasiado largo' not in env.chat().say('x' * 500).text


def test_typed_unknown_payment_is_rejected(env):
    chat = start_checkout(env)
    for value in ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'):
        chat.say(value)
    assert 'efectivo o transferencia' in chat.say('tarjeta').text


# --- Tildes, mayúsculas y emojis (10) ---

@pytest.mark.parametrize('message', ['2 POLLOS ENTEROS', '2 pollos énteros', '2 pollos enteros 🍗'])
def test_case_accents_and_emoji_in_product_text(env, message):
    assert 'Total: 83.000 COP' in env.chat().say(message).text


@pytest.mark.parametrize('message, product', [
    ('agregame 1 porción de papas', 'Porción de papas'),
    ('quiero 2 gaseosas personales', 'Gaseosa personal'),
    ('1 cuarto de pollo', 'Cuarto de pollo')])
def test_natural_phrases_add_the_right_product(env, message, product):
    assert f'× {product}' in env.chat().say(message).text


def test_greeting_alias_ignores_case_and_accents(env):
    assert env.chat().say('HÓLA').text.startswith('¡Hola')


def test_name_with_accents_and_enye_is_accepted(env):
    chat = start_checkout(env)
    assert chat.say('José Ñúñez').text == '¿Cuál es tu número de teléfono?'


def test_address_with_accents_and_symbols_is_accepted(env):
    chat = start_checkout(env)
    chat.say('Ana')
    chat.say('3011234567')
    assert 'observación' in chat.say('Cra 7 # 45-12, Barrio Chapinero (portería)').text


def test_only_emojis_get_a_friendly_answer(env):
    assert env.chat().say('🍗🍗🍗').text.startswith('Solo puedo ayudarte')
