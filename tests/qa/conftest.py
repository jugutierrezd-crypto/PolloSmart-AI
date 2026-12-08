"""Shared QA fixtures: temporary SQLite and simulated Telegram, never the real bot or database."""
import asyncio
import hashlib
import re
from functools import cache
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import pytest

from app.database.sqlite import initialize
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from dashboard.auth import make_password_hash

MAIN = Path(__file__).resolve().parents[2] / 'dashboard' / 'main.py'
PASSWORD = 'Contraseña ficticia de QA'


def pytest_configure(config):
    config.addinivalue_line('markers', 'qa: pruebas de QA del bot y del panel (tests/qa)')


class Chat:
    """One simulated Telegram customer talking to the conversation layer."""

    def __init__(self, conversation, sender):
        self.conversation, self.sender, self.session = conversation, sender, {}

    def say(self, message, first_name=None):
        return asyncio.run(self.conversation.respond(self.sender, self.session, message=message,
                                                     first_name=first_name))

    def tap(self, data):
        return asyncio.run(self.conversation.respond(self.sender, self.session, callback=data))

    @staticmethod
    def button(reply, prefix):
        return next(data for _, data in reply.buttons if data.startswith(prefix))

    def checkout(self, *, name='Ana', phone='3011234567', address='Calle 7 # 88', notes='sin observaciones',
                 payment='efectivo'):
        self.say('/finalizar')
        for value in (name, phone, address, notes):
            self.say(value)
        return self.tap(f'payment:{payment}')

    def order(self, text='2 pollos enteros', **details):
        """Confirm an order and return its id."""
        self.say(text)
        reply = self.tap(self.button(self.checkout(**details), 'confirm:'))
        return int(re.search(r'#(\d+)', reply.text)[1])


@pytest.fixture
def env(tmp_path):
    path = tmp_path / 'qa.sqlite3'
    initialize(path)
    restaurant = Restaurant(path)
    conversation = CustomerConversation(CustomerOrders(restaurant, 5000))
    return SimpleNamespace(path=path, restaurant=restaurant, conversation=conversation,
                           chat=lambda sender=123: Chat(conversation, sender))


@cache
def password_hash():
    return make_password_hash(PASSWORD)


@pytest.fixture
def panel(env, monkeypatch):
    """Open the dashboard with AppTest on the temporary database, already signed in unless told otherwise."""
    from streamlit.testing.v1 import AppTest

    def open_panel(page=None, *, signed_in=True, verifier=None, db=None, expires_in=3600):
        verifier = password_hash() if verifier is None else verifier
        monkeypatch.setenv('POLLOSMART_DB', str(env.path if db is None else db))
        monkeypatch.setenv('POLLOSMART_ADMIN_PASSWORD_HASH', verifier)
        app = AppTest.from_file(str(MAIN), default_timeout=30)
        if signed_in:
            fingerprint = hashlib.sha256(password_hash().encode()).digest()
            app.session_state['admin_session'] = (fingerprint, monotonic() + expires_in)
        app.run()
        if page:
            app.sidebar.radio[0].set_value(page).run()
        return app
    return open_panel


@pytest.fixture
def password():
    return PASSWORD
