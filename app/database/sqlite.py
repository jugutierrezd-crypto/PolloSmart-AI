"""SQLite connection setup and non-destructive catalog initialization."""
import argparse
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkstemp

DEFAULT_DB = Path(__file__).resolve().parents[2] / 'data' / 'pollosmart.sqlite3'
SCHEMA_VERSION = 5
MENU = (
    ('whole', 'Pollo entero', 'Una pieza entera', 'Pollos', 39000, 23000, 4),
    ('half', 'Medio pollo', 'Media pieza', 'Pollos', 22000, 12000, 2),
    ('quarter', 'Cuarto de pollo', 'Un cuarto de pieza', 'Pollos', 13000, 7500, 1),
    ('family-combo', 'Combo familiar', 'Combo con un pollo entero', 'Combos', 52000, 32000, 4),
    ('fries', 'Porción de papas', 'Porción individual', 'Acompañamientos', 7000, 3000, 0),
    ('soda-small', 'Gaseosa personal', 'Tamaño personal', 'Bebidas', 5000, 2500, 0),
    ('soda-family', 'Gaseosa familiar', 'Tamaño familiar', 'Bebidas', 9000, 5000, 0),
    ('arepas', 'Porción de arepas', 'Porción individual', 'Acompañamientos', 4000, 1500, 0),
    ('rice', 'Porción de arroz', 'Porción individual', 'Acompañamientos', 5000, 2000, 0),
)


@contextmanager
def transaction(path, *, write=True, foreign_keys=True):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON' if foreign_keys else 'PRAGMA foreign_keys = OFF')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
    finally:
        db.close()


def configured_db_path():
    return Path(os.getenv('POLLOSMART_DB') or DEFAULT_DB).expanduser().resolve()


def backup_before_migration(path):
    """Snapshot from a separate reader while initialize holds the writer lock."""
    source = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True)
    try:
        fd, name = mkstemp(prefix=f'{path.name}.', suffix='.bak', dir=path.parent)
        os.close(fd)
        try:
            destination = sqlite3.connect(name)
            try:
                source.backup(destination)
            finally:
                destination.close()
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    finally:
        source.close()


def initialize(path):
    """Initialize the configured DB, serializing validation and migration with SQLite writers.

    The writer transaction's commit is the validity boundary. Callers must not
    replace a database file in use; the lock cannot govern a different inode or
    prevent changes after it is released.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # SQLite's documented table-replacement procedure needs FK enforcement off
    # on this connection only; validate every reference before committing.
    with transaction(path, foreign_keys=False) as db:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        receipts = Path(__file__).with_name('migration_receipts.sql').read_text(encoding='utf-8')
        if version in (1, 2, 3, 4):
            backup_before_migration(path)
            _merge_closed_into_sent(db)  # v5 data step; must precede any copy into the new orders CHECK.
        if version == 4:
            pass
        elif version == 3:  # Only the receipts table is new in v4.
            _apply_script(db, receipts)
        else:
            _migrate_to_v3(db, path, version)
            _apply_script(db, receipts)
        _finish_v5(db)
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Database upgrade failed foreign key validation')
        db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')


def _migrate_to_v3(db, path, version):
    """Empty, v1 or v2 database up to the v3 schema (unchanged logic); initialize then adds v4."""
    schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')
    statements = [stmt.strip() for stmt in schema.split(';') if stmt.strip()]
    migration = Path(__file__).with_name('migration_admin.sql').read_text(encoding='utf-8')
    if version in (1, 2):
        if version == 1:
            migrate_v1(db, statements)
    elif version == 0 and not db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
    ).fetchone():
        for statement in statements:
            db.execute(statement)
        db.executemany('''INSERT INTO products
            (sku, name, description, category, price, cost, chicken_quarters)
            VALUES (?, ?, ?, ?, ?, ?, ?)''', MENU)
    else:
        raise ValueError('Unsupported database schema')
    for statement in migration.split(';'):
        if statement.strip():
            db.execute(statement)


def _apply_script(db, script):
    for statement in script.split(';'):
        if statement.strip():
            db.execute(statement)


def _merge_closed_into_sent(db):
    """v5: «ENVIADO» is the last state. Former closed orders become ENVIADO and keep their closing date.

    The old ENVIADO history row is dropped and the closing row is relabelled, so every order has a
    single move to ENVIADO and the sales date (the closing date) does not change.
    """
    db.execute("""DELETE FROM order_history WHERE new_status = 'ENVIADO'
                  AND order_id IN (SELECT id FROM orders WHERE status = 'COMPLETADO')""")
    db.execute("""UPDATE order_history SET old_status = 'EN_PROCESO', new_status = 'ENVIADO'
                  WHERE new_status = 'COMPLETADO'""")
    db.execute("UPDATE orders SET status = 'ENVIADO' WHERE status = 'COMPLETADO'")


def _finish_v5(db):
    """Drop unsent closing notices and rebuild orders whose CHECK still accepts COMPLETADO."""
    db.execute("DELETE FROM telegram_outbox WHERE event = 'COMPLETADO' AND sent_at IS NULL")
    sql = db.execute("SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = 'orders'").fetchone()[0]
    if 'COMPLETADO' not in sql:
        return
    schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')
    create = next(stmt.strip() for stmt in schema.split(';')
                  if stmt.strip().startswith('CREATE TABLE IF NOT EXISTS orders ('))
    columns = ', '.join(row['name'] for row in db.execute('PRAGMA table_info(orders)'))
    db.execute(create.replace('IF NOT EXISTS orders (', 'orders_v5 (', 1))
    db.execute(f'INSERT INTO orders_v5 ({columns}) SELECT {columns} FROM orders')
    db.execute('DROP TABLE orders')
    db.execute('ALTER TABLE orders_v5 RENAME TO orders')


def migrate_v1(db, statements):
    orders = next(stmt for stmt in statements if stmt.startswith('CREATE TABLE IF NOT EXISTS orders ('))
    db.execute(orders.replace('IF NOT EXISTS orders (', 'orders_v2 (', 1))
    columns = ('id, customer_id, request_key, address, created_at, subtotal, delivery_fee, '
               'discount, payment_method, payment_status, notes')
    db.execute(f'''INSERT INTO orders_v2 ({columns}, status)
                SELECT {columns}, CASE
                    WHEN status = 'EN_ESPERA' AND payment_status = 'PENDIENTE'
                         AND nullif(trim(payment_method), '') IS NULL
                         AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.order_id = orders.id)
                         AND NOT EXISTS (SELECT 1 FROM order_history h WHERE h.order_id = orders.id
                                         AND h.old_status = 'BORRADOR' AND h.new_status = 'EN_ESPERA')
                    THEN 'BORRADOR' ELSE status END
                FROM orders''')
    db.execute('DROP TABLE orders')
    db.execute('ALTER TABLE orders_v2 RENAME TO orders')
    for statement in statements:
        db.execute(statement)
    db.execute("""INSERT INTO order_history (order_id, old_status, new_status, actor)
                  SELECT id, 'EN_ESPERA', 'BORRADOR', 'migracion_v2'
                  FROM orders WHERE status = 'BORRADOR'""")


def main():
    parser = argparse.ArgumentParser(description='Initialize the PolloSmart SQLite database.')
    parser.add_argument('--db', type=Path, default=configured_db_path(),
                        help='SQLite path (default: POLLOSMART_DB or data/pollosmart.sqlite3)')
    args = parser.parse_args()
    initialize(args.db)
    print(f'Database ready: {args.db}')


if __name__ == '__main__':
    main()
