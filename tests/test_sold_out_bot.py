"""Bloque 3: el bot deja de ofrecer un producto agotado y lo explica con amabilidad."""
import asyncio

import pytest

from app.database.sqlite import initialize
from app.services.catalog import Catalog
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.tools.customer_tools import CustomerTools


@pytest.fixture
def env(tmp_path):
    path = tmp_path / 'soldout.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    conversation = CustomerConversation(CustomerOrders(restaurant, 5000))
    catalog = Catalog(path)
    whole = next(p['id'] for p in restaurant.available_products() if p['name'] == 'Pollo entero')
    session = {}

    def say(message):
        return asyncio.run(conversation.respond(123, session, message=message))

    def tap(data):
        return asyncio.run(conversation.respond(123, session, callback=data))

    def sell_out(available=False):
        catalog.update_product(whole, available=available)

    return type('Env', (), dict(path=path, restaurant=restaurant, whole=whole, say=staticmethod(say),
                                tap=staticmethod(tap), sell_out=staticmethod(sell_out),
                                tools=CustomerTools(conversation.orders, 123)))


def test_sold_out_product_hidden_from_menu(env):
    env.sell_out()
    assert all(p['id'] != env.whole for p in env.tools.products())
    pages = [env.tap(f'cat:{i}:0') for i in range(5)]
    assert all(f'add:{env.whole}:1' not in dict(page.buttons).values() for page in pages)


@pytest.mark.parametrize('phrase', ['2 pollos enteros', 'quiero pollo entero', '1 POLLO ENTERO 🍗', 'dame 1 pollo entero'])
def test_typing_sold_out_product_explains_kindly(env, phrase):
    env.sell_out()
    reply = env.say(phrase)
    assert reply.text == '😔 Por ahora se nos agotó Pollo entero. Mirá otras opciones en la carta.'
    assert ('🍗 Ver carta', 'menu:0') in reply.buttons
    assert env.tools.cart() is None


def test_old_add_button_explains_sold_out(env):
    env.sell_out()
    reply = env.tap(f'add:{env.whole}:1')
    assert reply.text.startswith('😔 Por ahora se nos agotó Pollo entero.')


def test_unknown_product_button_keeps_generic_text(env):
    assert env.tap('add:99999:1').text == 'Ese producto ya no está disponible.'


def test_unknown_product_text_keeps_generic_text(env):
    assert env.say('2 hamburguesas').text.startswith('No pude identificar ese producto')


def test_cart_with_sold_out_product_blocks_checkout(env):
    env.say('2 pollos enteros')
    env.sell_out()
    cart = env.say('/carrito')
    assert '😔 Se agotó: Pollo entero. Quitalo con 🗑️ para poder finalizar el pedido.' in cart.text
    assert not any(data.startswith('checkout:') for _, data in cart.buttons)
    assert ('🗑️', f'del:{env.whole}') in cart.buttons
    assert 'Se agotó' in env.say('/finalizar').text


def test_removing_sold_out_line_allows_checkout(env):
    env.say('2 pollos enteros')
    env.say('1 gaseosa personal')
    env.sell_out()
    cart = env.tap(f'del:{env.whole}')
    assert 'Se agotó' not in cart.text and any(d.startswith('checkout:') for _, d in cart.buttons)


def test_product_back_in_stock_is_offered_again(env):
    env.sell_out()
    env.sell_out(available=True)
    assert 'Pollo entero' in env.say('1 pollo entero').text
    assert env.tools.cart()['items'][0]['product_id'] == env.whole


def test_sold_out_after_summary_still_refused_at_confirmation(env):
    env.say('1 pollo entero')
    env.say('/finalizar')
    for value in ('Ana', '3011234567', 'Calle 7 # 88', 'sin observaciones'):
        env.say(value)
    summary = env.tap('payment:efectivo')
    env.sell_out()
    reply = env.tap(next(d for _, d in summary.buttons if d.startswith('confirm:')))
    assert reply.text == 'Hay un producto no disponible. Quitalo del carrito y revisá el resumen.'
    assert env.restaurant.current_orders() == []


def test_sold_out_list_is_read_only_and_owner_independent(env):
    env.sell_out()
    assert env.tools.sold_out() == [{'id': env.whole, 'name': 'Pollo entero'}]
    assert CustomerTools(env.tools._orders, 456).sold_out() == env.tools.sold_out()
