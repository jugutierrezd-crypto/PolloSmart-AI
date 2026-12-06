"""Administrative access to the shared product catalog; deactivate rather than delete."""
from pathlib import Path
from sqlite3 import IntegrityError, SQLITE_CONSTRAINT_UNIQUE

from app.database.sqlite import transaction
from app.services.restaurant import find, integer, text

_PRODUCT = 'SELECT * FROM products WHERE id = ?'


def _description(value):
    if not isinstance(value, str):
        raise ValueError('Expected a text description')
    return value.strip()


def _available(value):
    if type(value) not in (bool, int) or value not in (0, 1):
        raise ValueError('Availability must be true or false')
    return int(value)


_FIELDS = {
    'sku': text, 'name': text, 'description': _description, 'category': text,
    'price': integer, 'cost': integer, 'chicken_quarters': integer, 'available': _available,
}


def _fields(values):
    if not values or values.keys() - _FIELDS.keys():
        raise ValueError('Expected one or more editable product fields')
    return {field: _FIELDS[field](value) for field, value in values.items()}


def _write(db, sql, args):
    try:
        return db.execute(sql, args)
    except IntegrityError as error:
        if error.sqlite_errorcode != SQLITE_CONSTRAINT_UNIQUE:
            raise
        raise ValueError('Product SKU already exists') from error


class Catalog:
    def __init__(self, path):
        self.path = Path(path)

    def list_products(self):
        """Return all product records (including inactive ones) ordered by ID."""
        with transaction(self.path, write=False) as db:
            return [dict(row) for row in db.execute('SELECT * FROM products ORDER BY id')]

    def get_product(self, product_id):
        with transaction(self.path, write=False) as db:
            return dict(find(db, _PRODUCT, integer(product_id, 1)))

    def create_product(self, *, sku, name, description, category, price, cost, chicken_quarters, available=True):
        """Validate and insert a product; return its ID."""
        fields = _fields(dict(sku=sku, name=name, description=description, category=category,
                              price=price, cost=cost, chicken_quarters=chicken_quarters, available=available))
        with transaction(self.path) as db:
            return _write(db, '''INSERT INTO products
                (sku, name, description, category, price, cost, chicken_quarters, available)
                VALUES (:sku, :name, :description, :category, :price, :cost, :chicken_quarters, :available)''',
                          fields).lastrowid

    def update_product(self, product_id, **changes):
        """Atomically update only the supplied catalog fields. No historical rows are written."""
        product_id = integer(product_id, 1)
        fields = _fields(changes)
        setters = ', '.join(f'{field} = ?' for field in fields)
        with transaction(self.path) as db:
            result = _write(db, f'UPDATE products SET {setters} WHERE id = ?', (*fields.values(), product_id))
            if not result.rowcount:
                raise ValueError('Product not found')
