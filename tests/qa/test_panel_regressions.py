"""QA del panel, segunda ronda: regresión y variantes de B-E1 y B-E2 (8 pruebas)."""
from datetime import datetime

import pytest

from app.services.catalog import Catalog
from dashboard.order_queries import BOGOTA, order_page

pytestmark = pytest.mark.qa
ADMIN = 'administrador'
HISTORY = ('COMPLETADO', 'CANCELADO')


def today():
    return datetime.now(BOGOTA).date()


def complete(env, order_id):
    for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
        env.restaurant.update_status(order_id, status, actor=ADMIN)


def history_ids(env, search):
    return [row['id'] for row in order_page(env.path, today(), today(), statuses=HISTORY, search=search)[0]]


# --- B-E1: búsqueda sin tildes fuera del tablero activo ---

def test_be1_regression_enye_in_history(env):
    order_id = env.chat().order(name='José Ñúñez')
    complete(env, order_id)
    assert history_ids(env, 'nunez') == [order_id]


def test_be1_variant_accented_search_finds_plain_name(env):
    order_id = env.chat().order(name='Maria Lopez')
    complete(env, order_id)
    assert history_ids(env, 'MARÍA') == [order_id]


def test_be1_variant_cancelled_orders(env):
    chat = env.chat()
    order_id = chat.order(name='Ángela Ruíz')
    chat.say(f'/cancelar {order_id} Motivo')
    assert history_ids(env, 'angela ruiz') == [order_id]


def test_be1_variant_history_view_search(env, panel):
    order_id = env.chat().order(name='Raúl Peña')
    complete(env, order_id)
    app = panel('Historial')
    app.text_input(key='Historial-search').set_value('raul pena').run()
    assert not app.exception
    assert any(button.key == f'open-{order_id}' for button in app.button)


# --- B-E2: categorías escritas de distinta forma en el panel ---

def add_product(env, sku, category, name='Producto QA'):
    Catalog(env.path).create_product(sku=sku, name=name, description='QA', category=category,
                                     price=5000, cost=1000, chicken_quarters=0)


def test_be2_regression_lowercase_category(env):
    add_product(env, 'qa-1', 'pollos')
    labels = [label for label, _ in env.chat().say('/menu').buttons]
    assert labels.count('Pollos') == 1 and 'pollos' not in labels


def test_be2_variant_accents_and_spaces(env):
    add_product(env, 'qa-1', 'ACOMPANAMIENTOS')
    add_product(env, 'qa-2', 'Acompañamientos  ', name='Otro producto QA')
    labels = [label for label, _ in env.chat().say('/menu').buttons]
    assert labels[:4] == ['Pollos', 'Combos', 'Acompañamientos', 'Bebidas']


def test_be2_variant_grouped_products_are_listed_together(env):
    add_product(env, 'qa-1', 'bebidas', name='Limonada QA')
    drinks = env.chat().tap('cat:3:0').text
    assert 'Gaseosa personal' in drinks and 'Limonada QA' in drinks


def test_be2_variant_new_category_still_appears(env):
    add_product(env, 'qa-1', 'Postres', name='Flan QA')
    menu = env.chat().say('/menu')
    assert ('Postres', 'cat:4:0') in menu.buttons
    assert 'Flan QA: 5.000 COP' in env.chat().tap('cat:4:0').text
