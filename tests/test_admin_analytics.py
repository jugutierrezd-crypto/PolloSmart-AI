import csv
import io
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.database.sqlite import initialize
from app.services.restaurant import Restaurant


class AdminTests(unittest.TestCase):
    def setUp(self):
        from app.services.analytics import Analytics
        from app.services.catalog import Catalog

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'admin.sqlite3'
        initialize(self.path)
        self.catalog = Catalog(self.path)
        self.analytics = Analytics(self.path)
        self.restaurant = Restaurant(self.path)
        self.customer = self.restaurant.register_customer('Private Name', 97531246, 'Secret Phone', 'Secret Address')
        self.product = self.restaurant.available_products()[0]['id']

    def order(self, key, *, product=None):
        order_id = self.restaurant.create_order(self.customer, 'Private Delivery', key,
                                                delivery_fee=1000, discount=500, notes='Private Notes')
        self.restaurant.add_product(order_id, product or self.product, 2)
        return order_id

    def test_catalog_uses_bot_products_and_preserves_snapshots(self):
        product = self.catalog.create_product(sku=' new ', name=' Especial ', description='',
                                              category=' Carta ', price=12000, cost=5000, chicken_quarters=2)
        old = self.order('old', product=product)
        self.catalog.update_product(product, name='Especial nuevo', price=14000, cost=6000, chicken_quarters=3)
        new = self.order('new', product=product)
        self.catalog.update_product(product, available=False)
        self.assertNotIn(product, [p['id'] for p in self.restaurant.available_products()])
        self.assertEqual(self.catalog.list_products()[-1], self.catalog.get_product(product))
        self.assertEqual(self.catalog.get_product(product), dict(id=product, sku='new', name='Especial nuevo',
                         description='', category='Carta', price=14000, cost=6000, chicken_quarters=3, available=0))
        for order_id, expected in ((old, (12000, 5000, 4, 24500)), (new, (14000, 6000, 6, 28500))):
            order = self.restaurant.get_order(order_id)
            item = order['items'][0]
            self.assertEqual((item['unit_price'], item['unit_cost'], item['chicken_quarters'], order['total']), expected)

    def test_catalog_rejects_invalid_or_duplicate_changes_atomically(self):
        before = self.catalog.list_products()
        for values in ({'price': True}, {'cost': -1}, {'chicken_quarters': 2**63}, {'available': '0'},
                       {'sku': ' half '}, {'name': ' '}, {'category': None}, {'description': False}, {'id': 3}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.catalog.update_product(self.product, **values)
            self.assertEqual(self.catalog.list_products(), before)
        with self.assertRaisesRegex(ValueError, 'SKU'):
            self.catalog.create_product(sku='whole', name='Duplicate', description='', category='Carta',
                                        price=1, cost=0, chicken_quarters=0)
        with self.assertRaises(ValueError):
            self.catalog.update_product(999, available=True)
        self.assertEqual(self.catalog.list_products(), before)

    def test_invalid_catalog_creates_preserve_catalog_and_all_order_records(self):
        order_id = self.order('invalid-product-guard')
        self.restaurant.confirm_order(order_id)
        self.restaurant.update_status(order_id, 'EN_PROCESO', actor='administrador')
        self.restaurant.register_payment(order_id, 'Efectivo sintético', 1000)
        products = self.catalog.list_products()
        order = self.restaurant.get_order(order_id)
        history = self.restaurant.history(order_id)
        # The populated synthetic store includes items, payments, history and outbox.
        before = self.path.read_bytes()
        valid = dict(sku='new-special', name='Especial sintético', category='Carta',
                     description='', price=1000, cost=500, chicken_quarters=2, available=True)
        text_error = 'Expected non-empty text'
        integer_error = 'Expected an integer between 0 and the SQLite integer limit'
        for field, value, error in (
            ('sku', ' ', text_error),
            ('name', '', text_error),
            ('category', None, text_error),
            ('price', True, integer_error),
            ('cost', -1, integer_error),
            ('chicken_quarters', 2**63, integer_error),
            ('available', '0', 'Availability must be true or false'),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValueError) as rejected:
                    self.catalog.create_product(**dict(valid, **{field: value}))
                self.assertEqual(str(rejected.exception), error)
                self.assertEqual(self.catalog.list_products(), products)
                self.assertEqual(self.restaurant.get_order(order_id), order)
                self.assertEqual(self.restaurant.history(order_id), history)
                self.assertEqual(self.path.read_bytes(), before)

    def test_expenses_reuse_validations_and_report_on_local_date(self):
        expense = self.analytics.register_expense('2026-05-02', ' Servicios ', ' Agua ', 300)
        self.assertEqual(self.restaurant.get_expense(expense), dict(id=expense, date='2026-05-02',
                             category='Servicios', description='Agua', amount=300))
        for values in (('2026-02-30', 'Servicios', 'Agua', 300), ('2026-05-02', ' ', 'Agua', 300),
                       ('2026-05-02', 'Servicios', 'Agua', 0)):
            with self.assertRaises(ValueError):
                self.analytics.register_expense(*values)
        self.assertEqual(self.analytics.report('2026-05-02', '2026-05-02')['totals']['operating_expenses'], 300)
        self.assertEqual(self.analytics.report(end_date='2026-05-01')['totals']['operating_expenses'], 0)

    def fixture(self):
        sold = self.order('secret-sale-key')
        cancelled = self.order('secret-cancel-key')
        draft = self.order('secret-draft-key')
        for order_id in (sold, cancelled):
            self.restaurant.confirm_order(order_id)
        for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
            self.restaurant.update_status(sold, status, actor='administrador')
        for status, amount in (('RECIBIDO', 500), ('RECIBIDO', 200), ('RECHAZADO', 99), ('PENDIENTE', 98)):
            self.restaurant.register_payment(sold, 'Private Payment Method', amount, status=status)
        self.restaurant.register_payment(cancelled, 'Private Payment Method', 400)
        self.restaurant.cancel_order(cancelled, 'Private Cancellation', 'administrador', incurred_cost=30, refunded=20)
        self.catalog.update_product(self.product, price=1, cost=1, chicken_quarters=1, name='Private Catalog Text')
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE orders SET created_at = '2026-05-02 04:59:59' WHERE id = ?", (sold,))
            db.execute("UPDATE orders SET created_at = '2026-05-02 05:00:00' WHERE id IN (?, ?)", (draft, cancelled))
            db.execute("UPDATE order_history SET changed_at = '2026-05-02 06:00:00' WHERE new_status = 'COMPLETADO'")
            db.execute("UPDATE payments SET created_at = '2026-05-02 05:00:00'")
            db.execute("UPDATE payments SET created_at = '2026-05-03 05:00:00' WHERE amount = 200")
            db.execute("UPDATE cancellations SET cancelled_at = '2026-05-02 07:00:00'")
        return sold

    def test_report_uses_bogota_event_dates_and_historical_snapshots(self):
        self.fixture()
        report = self.analytics.report('2026-05-02', '2026-05-02')
        self.assertEqual(report['totals'], dict(completed_orders=1, completed_sales=78500, product_cost=46000,
                         chicken_quarters=8, payments_received=900, cancellation_costs=30, refunds=20,
                         operating_expenses=0))
        self.assertEqual(report['by_date'], {'2026-05-02': report['totals']})
        self.assertEqual(report['by_hour'], {1: dict(completed_orders=1, completed_sales=78500)})
        self.assertEqual(report['by_product'][self.product], dict(quantity=2, item_sales=78000,
                         product_cost=46000, chicken_quarters=8))
        self.assertEqual(report['by_state'], {'BORRADOR': 1, 'CANCELADO': 1})
        self.assertEqual(self.analytics.report(start_date='2026-05-03')['totals']['payments_received'], 200)
        self.assertEqual(self.analytics.report(end_date='2026-05-01')['totals']['completed_sales'], 0)
        for bounds in [('2026-05-03', '2026-05-02'), ('2026-02-30', None), ('20260502', None)]:
            with self.assertRaises(ValueError):
                self.analytics.report(*bounds)

    def test_completeness_discloses_missing_completion_history(self):
        sold = self.fixture()
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM order_history WHERE order_id = ? AND new_status = 'COMPLETADO'", (sold,))
        report = self.analytics.report('2026-05-01', '2026-05-01')
        self.assertEqual(report['totals']['completed_sales'], 78500)
        self.assertEqual(report['completeness']['completion_date_fallbacks'], 1)
        self.assertTrue(report['completeness']['guidance'])

    def test_csv_exports_are_deterministic_and_allowlist_only(self):
        self.fixture()
        aggregate = self.analytics.aggregate_csv('2026-05-02', '2026-05-02')
        orders = self.analytics.orders_csv('2026-05-02', '2026-05-02')
        self.assertEqual(aggregate, self.analytics.aggregate_csv('2026-05-02', '2026-05-02'))
        self.assertEqual(orders, self.analytics.orders_csv('2026-05-02', '2026-05-02'))
        for export in (aggregate, orders):
            for private in ('Private', 'Secret', 'secret-', '97531246', 'customer', 'request_key', 'order_id'):
                self.assertNotIn(private, export)
        rows = list(csv.reader(io.StringIO(aggregate)))
        self.assertEqual(rows[0], ['section', 'group', 'metric', 'value'])
        self.assertIn(['totals', '', 'payments_received', '900'], rows)
        self.assertEqual(list(csv.reader(io.StringIO(orders))), [
            ['created_date', 'status', 'subtotal', 'delivery_fee', 'discount', 'total'],
            ['2026-05-02', 'CANCELADO', '78000', '1000', '500', '78500'],
            ['2026-05-02', 'BORRADOR', '78000', '1000', '500', '78500'],
        ])
