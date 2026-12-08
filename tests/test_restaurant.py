import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from app.database import sqlite as database
from app.database.sqlite import initialize
from app.services.restaurant import Restaurant


class RestaurantTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'test.sqlite3'
        initialize(self.path)
        self.service = Restaurant(self.path)

    def customer(self):
        return self.service.register_customer('Ana', 123, '555', 'Calle 1')

    def order(self):
        order_id = self.service.create_order(self.customer(), 'Calle 2', 'request-1')
        self.service.add_product(order_id, self.service.available_products()[0]['id'], 2)
        return order_id

    def test_schema(self):
        with sqlite3.connect(self.path) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            self.assertEqual(tables, {'customers', 'products', 'orders', 'order_items',
                                     'order_history', 'cancellations', 'expenses', 'payments', 'cancellation_requests',
                                     'telegram_outbox', 'payment_receipts'})
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_migrate_v1_preserves_history_and_references(self):
        legacy = self.path.with_name('legacy.sqlite3')
        with sqlite3.connect(legacy) as db:
            db.executescript(Path(__file__).with_name('schema_v1.sql').read_text())
            db.executescript("""
                PRAGMA user_version=1;
                INSERT INTO customers (id, name, telegram_id, phone, address)
                    VALUES (9, 'Ana', 123, '1234567', 'Calle 1');
                INSERT INTO products VALUES (3, 'custom', 'Especial', 'Día', 'Carta', 3000, 1000, 0, 0);
                INSERT INTO orders (id, customer_id, request_key, address, status, delivery_fee, discount, subtotal)
                    VALUES (7, 9, 'previo', 'Calle 1', 'EN_ESPERA', 500, 0, 6000),
                           (8, 9, 'confirmado', 'Calle 1', 'EN_PROCESO', 500, 0, 0),
                           (10, 9, 'pago-legacy', 'Calle 1', 'EN_ESPERA', 500, 0, 0);
                INSERT INTO order_items (order_id, product_id, quantity, unit_price, unit_cost, chicken_quarters)
                    VALUES (7, 3, 2, 3000, 1000, 0);
                INSERT INTO order_history (order_id, new_status, actor) VALUES (7, 'EN_ESPERA', 'sistema');
                INSERT INTO payments (order_id, method, amount, status) VALUES (8, 'efectivo', 500, 'RECIBIDO'), (10, 'efectivo', 500, 'RECIBIDO');
            """)
        initialize(legacy)
        initialize(legacy)
        service = Restaurant(legacy)
        draft = service.get_order(7)
        self.assertEqual((draft['status'], draft['total'], draft['items'][0]['product_id']), ('BORRADOR', 6500, 3))
        self.assertEqual([h['new_status'] for h in service.history(7)], ['EN_ESPERA', 'BORRADOR'])
        confirmed = service.get_order(8)
        self.assertEqual((confirmed['status'], confirmed['payments'][0]['amount']), ('EN_PROCESO', 500))
        self.assertEqual(service.get_order(10)['status'], 'EN_ESPERA')
        self.assertEqual([o['id'] for o in service.current_orders()], [8, 10])
        self.assertEqual(service.available_products(), [])
        with sqlite3.connect(legacy) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (4,))
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_old_schema_requires_writer_then_concurrent_initializers_migrate_once(self):
        schemas = {1: Path(__file__).with_name('schema_v1.sql'),
                   2: Path(database.__file__).with_name('schema.sql')}
        for version, schema in schemas.items():
            with self.subTest(version=version):
                self.check_concurrent_initializers(version, schema)

    def check_concurrent_initializers(self, version, schema):
        legacy = self.path.with_name(f'legacy-v{version}.sqlite3')
        connect = sqlite3.connect
        backup_pattern = f'{legacy.name}.*.bak'
        with closing(connect(legacy)) as db, db:
            db.executescript(schema.read_text(encoding='utf-8'))
            db.execute(f'PRAGMA user_version = {version}')
            db.execute("INSERT INTO customers (name, telegram_id, phone, address) VALUES ('Synthetic', 42, '0', 'Synthetic')")
        before = legacy.read_bytes()
        with closing(connect(legacy)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            with patch('sqlite3.connect', side_effect=lambda *a, **kw: connect(*a, **{'timeout': 0, **kw})):
                with self.assertRaisesRegex(sqlite3.OperationalError, '^database is locked$') as busy:
                    initialize(legacy)
                self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
            self.assertTrue(writer.in_transaction)
            self.assertEqual(legacy.read_bytes(), before)
            self.assertEqual(list(legacy.parent.glob(backup_pattern)), [])

        start = Barrier(2, timeout=5)

        def initialize_together():
            start.wait()
            return initialize(legacy)

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(initialize_together) for _ in range(2)]
            self.assertEqual([attempt.result() for attempt in attempts], [None, None])
        backups = list(legacy.parent.glob(backup_pattern))
        self.assertEqual(len(backups), 1)
        with closing(connect(backups[0])) as backup, closing(connect(legacy)) as db:
            self.assertEqual(backup.execute('PRAGMA user_version').fetchone(), (version,))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (4,))
            self.assertEqual(db.execute('SELECT name FROM customers').fetchall(), [('Synthetic',)])
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_failed_migration_rolls_back(self):
        legacy = self.path.with_name('invalid-legacy.sqlite3')
        with sqlite3.connect(legacy) as db:
            db.executescript(Path(__file__).with_name('schema_v1.sql').read_text())
            db.execute('PRAGMA user_version = 1')
            db.execute("INSERT INTO orders (customer_id, request_key, address, delivery_fee, discount) VALUES (9, 'old', 'Calle 1', 0, 0)")
        with self.assertRaisesRegex(ValueError, 'foreign key validation'):
            initialize(legacy)
        with sqlite3.connect(legacy) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (1,))
            self.assertEqual(db.execute('SELECT status FROM orders').fetchone(), ('EN_ESPERA',))
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'orders_v2'").fetchone())

    def test_menu(self):
        expected = [(39000, 23000, 4), (22000, 12000, 2), (13000, 7500, 1),
                    (52000, 32000, 4), (7000, 3000, 0), (5000, 2500, 0),
                    (9000, 5000, 0), (4000, 1500, 0), (5000, 2000, 0)]
        self.assertEqual([(p['price'], p['cost'], p['chicken_quarters'])
                          for p in self.service.available_products()], expected)

    def test_customer(self):
        self.assertGreater(self.customer(), 0)
        with self.assertRaises(sqlite3.IntegrityError):
            self.customer()

    def test_create_order(self):
        customer = self.customer()
        order_id = self.service.create_order(customer, 'Calle 2', 'request-1')
        order = self.service.get_order(order_id)
        self.assertEqual((order['customer_id'], order['address'], order['status'], order['items']),
                         (customer, 'Calle 2', 'BORRADOR', []))

    def test_total(self):
        order = self.service.get_order(self.order())
        self.assertEqual((order['subtotal'], order['total']), (78000, 78000))
        order_id = self.service.create_order(order['customer_id'], 'Calle 2', 'request-2',
                                             delivery_fee=4000, discount=3000)
        self.service.add_product(order_id, self.service.available_products()[0]['id'], 1)
        self.assertEqual(self.service.get_order(order_id)['total'], 40000)

    def test_valid_status(self):
        order_id = self.order()
        self.service.confirm_order(order_id)
        self.assertEqual(self.service.get_order(order_id)['status'], 'EN_ESPERA')
        with self.assertRaises(ValueError):
            self.service.update_status(order_id, 'EN_PROCESO', actor='cliente')
        for status in ('EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
            self.service.update_status(order_id, status, actor='administrador')
        self.assertEqual(self.service.get_order(order_id)['status'], 'COMPLETADO')

    def test_invalid_status_is_atomic(self):
        order_id = self.order()
        before = self.service.get_order(order_id), self.service.history(order_id)
        with self.assertRaises(ValueError):
            self.service.update_status(order_id, 'ENVIADO')
        self.assertEqual((self.service.get_order(order_id), self.service.history(order_id)), before)

    def test_authorized_cancellation(self):
        order_id = self.order()
        customer = self.service.get_order(order_id)['customer_id']
        self.service.confirm_order(order_id)
        self.service.cancel_order(order_id, 'Cambio de planes', 'cliente', customer_id=customer)
        order = self.service.get_order(order_id)
        self.assertEqual((order['status'], order['cancellation']['order_value']), ('CANCELADO', 78000))
        order_id = self.service.create_order(customer, 'Calle 2', 'request-2')
        self.service.add_product(order_id, self.service.available_products()[0]['id'], 1)
        self.service.confirm_order(order_id)
        self.service.cancel_order(order_id, 'Sin stock', 'administrador', incurred_cost=1000)
        self.assertEqual(self.service.get_order(order_id)['cancellation']['incurred_cost'], 1000)

    def test_rejected_cancellation(self):
        order_id = self.order()
        customer = self.service.get_order(order_id)['customer_id']
        self.service.confirm_order(order_id)
        for status in ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO'):
            if status != 'EN_ESPERA':
                self.service.update_status(order_id, status, actor='administrador')
            before = self.service.get_order(order_id), self.service.history(order_id)
            with self.assertRaises(ValueError):
                self.service.cancel_order(order_id, 'Motivo', 'cliente',
                                          customer_id=customer + (status == 'EN_ESPERA'))
            if status in ('ENVIADO', 'COMPLETADO'):
                with self.assertRaises(ValueError):
                    self.service.cancel_order(order_id, 'Motivo', 'administrador')
            self.assertEqual((self.service.get_order(order_id), self.service.history(order_id)), before)

    def test_history_persists(self):
        order_id = self.order()
        self.service.confirm_order(order_id, actor='staff-1')
        history = Restaurant(self.path).history(order_id)
        self.assertEqual([(h['old_status'], h['new_status']) for h in history],
                         [(None, 'BORRADOR'), ('BORRADOR', 'EN_ESPERA')])
        self.assertEqual(history[-1]['actor'], 'staff-1')

    def test_historical_prices_survive_menu_edit(self):
        order_id = self.order()
        item = self.service.get_order(order_id)['items'][0]
        self.service.update_product_prices(item['product_id'], 41000, 25000)
        initialize(self.path)
        self.assertEqual(self.service.available_products()[0]['price'], 41000)
        self.assertEqual(self.service.get_order(order_id)['items'][0], item)
        self.assertEqual((item['unit_price'], item['unit_cost'], item['chicken_quarters']),
                         (39000, 23000, 8))

    def test_duplicate_orders(self):
        customer = self.customer()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.service.create_order, customer, 'Calle 2', 'request-1')
            second = pool.submit(self.service.create_order, customer, 'Calle 2', 'request-1')
            original = first.result()
            self.assertEqual(second.result(), original)
        self.assertEqual(self.service.create_order(customer, 'Calle 2', 'request-1'), original)
        with self.assertRaises(ValueError):
            self.service.create_order(customer, 'Different', 'request-1')
        self.assertEqual(self.service.get_order(original)['address'], 'Calle 2')
        self.assertEqual(len(self.service.history(original)), 1)

    def test_payment(self):
        order_id = self.order()
        self.service.confirm_order(order_id)
        self.service.register_payment(order_id, 'efectivo', 20000)
        self.assertEqual(self.service.get_order(order_id)['payment_status'], 'PARCIAL')
        self.service.register_payment(order_id, 'efectivo', 58000)
        order = self.service.get_order(order_id)
        self.assertEqual((order['payment_status'], order['payment_method']), ('PAGADO', 'efectivo'))
        self.assertEqual([p['amount'] for p in order['payments']], [20000, 58000])
        with self.assertRaises(ValueError):
            self.service.register_payment(order_id, 'efectivo', 1)
        self.assertEqual(self.service.get_order(order_id), order)

    def test_expense(self):
        expense = self.service.register_expense('2026-01-01', 'Servicios', 'Agua', 30000)
        self.assertEqual(self.service.get_expense(expense)['amount'], 30000)
