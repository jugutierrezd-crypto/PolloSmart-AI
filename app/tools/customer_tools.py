"""Explicit capabilities bound to a verified Telegram sender, not model arguments."""
from app.services.restaurant import integer


class CustomerTools:
    def __init__(self, orders, telegram_id):
        self._orders = orders
        self._sender = integer(telegram_id, 1)

    def products(self):
        return self._orders.products()

    def sold_out(self):
        return self._orders.sold_out()

    def attach_receipt(self, file_id, unique_id, kind, order_id=None):
        return self._orders.attach_receipt(self._sender, file_id, unique_id, kind, order_id)

    def receipt_forwarded(self, receipt_id):
        return self._orders.receipt_forwarded(receipt_id)

    def create_draft(self):
        return self._orders.draft(self._sender, create=True)

    def cart(self):
        return self._orders.draft(self._sender)

    def add_product(self, order_id, product_id, quantity):
        return self._orders.item(self._sender, order_id, product_id, quantity, 'add')

    def change_quantity(self, order_id, product_id, quantity):
        return self._orders.item(self._sender, order_id, product_id, integer(quantity, 1), 'set')

    def remove_product(self, order_id, product_id):
        return self._orders.item(self._sender, order_id, product_id, 0, 'set')

    def calculate_total(self):
        cart = self.cart()
        return cart['total'] if cart else 0

    def confirm_order(self, order_id, key, expected=None, details=None):
        return self._orders.confirm(self._sender, order_id, key, expected, details)

    def orders(self, before=None):
        if before is not None:
            integer(before, 1)
        return self._orders.orders(self._sender, before=before)

    def status(self, order_id):
        return self._orders.status(self._sender, order_id)

    def request_cancellation(self, order_id, reason):
        return self._orders.cancel(self._sender, order_id, reason)

    def discard_draft(self, order_id):
        return self._orders.cancel(self._sender, order_id, 'Borrador descartado por el cliente', draft_only=True)
