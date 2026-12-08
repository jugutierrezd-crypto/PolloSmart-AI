"""QA del bot, segunda ronda: regresión y variantes de A-E1, A-E2 y A-E3 (12 pruebas)."""
import pytest

pytestmark = pytest.mark.qa


# --- A-E1: productos escritos con plurales en «es», emojis o signos ---

def test_ae1_regression_plural_es(env):
    assert '• 2 × Gaseosa personal' in env.chat().say('quiero 2 gaseosas personales').text


def test_ae1_variant_remove_with_plural_es(env):
    chat = env.chat()
    chat.say('1 gaseosa personal')
    assert chat.say('quitar gaseosas personales').text.startswith('🛒 Tu carrito está vacío.')


def test_ae1_variant_change_with_punctuation(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    assert '• 3 × Pollo entero' in chat.say('cambiar a 3 pollos enteros!!').text


def test_ae1_variant_inverted_marks_and_plural(env):
    assert '• 2 × Porción de papas' in env.chat().say('¡2 porciones de papas!').text


# --- A-E2: cantidades de 3 o más cifras ---

def test_ae2_regression_three_digits(env):
    assert 'entre 1 y 99' in env.chat().say('100 pollos enteros').text


def test_ae2_variant_change_to_three_digits(env):
    chat = env.chat()
    chat.say('1 pollo entero')
    assert 'entre 1 y 99' in chat.say('cambiar a 100 pollos enteros').text


def test_ae2_variant_phrase_with_three_digits(env):
    assert 'entre 1 y 99' in env.chat().say('agregame 150 porción de papas').text


def test_ae2_variant_four_digits(env):
    assert 'entre 1 y 99' in env.chat().say('1000 pollos enteros').text


# --- A-E3: palabras de navegación fuera de la compra ---

def test_ae3_regression_plain_cancel(env):
    assert env.chat().say('cancelar').text.startswith('Para cancelar, indicá el número de pedido')


@pytest.mark.parametrize('message', ['volver', 'INICIO', '/inicio'])
def test_ae3_variants_go_home(env, message):
    assert env.chat().say(message).text == '🏠 ¿Qué querés hacer?'


# --- A-E4 (ciclo 2): cantidades de cualquier longitud ---

def test_ae4_regression_many_digits(env):
    assert 'entre 1 y 99' in env.chat().say('12345 pollos enteros').text


def test_ae4_variant_change_keeps_previous_quantity(env):
    chat = env.chat()
    chat.say('2 pollos enteros')
    assert 'entre 1 y 99' in chat.say('cambiar a 2500 pollos enteros').text
    assert '• 2 × Pollo entero' in chat.say('/carrito').text


def test_ae4_variant_huge_number_does_not_touch_database(env):
    assert 'entre 1 y 99' in env.chat().say('9' * 30 + ' pollos enteros').text
    assert env.restaurant.list_orders() == []


def test_ae4_variant_leading_zeros(env):
    assert '• 7 × Pollo entero' in env.chat().say('007 pollos enteros').text
