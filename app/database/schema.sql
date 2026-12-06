CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    telegram_id INTEGER NOT NULL UNIQUE,
    phone TEXT NOT NULL,
    address TEXT NOT NULL,
    registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    price INTEGER NOT NULL CHECK (price >= 0),
    cost INTEGER NOT NULL CHECK (cost >= 0),
    available INTEGER NOT NULL DEFAULT 1 CHECK (available IN (0, 1)),
    chicken_quarters INTEGER NOT NULL CHECK (chicken_quarters >= 0)
) STRICT;

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    request_key TEXT NOT NULL,
    address TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    subtotal INTEGER NOT NULL DEFAULT 0 CHECK (subtotal >= 0),
    delivery_fee INTEGER NOT NULL CHECK (delivery_fee >= 0),
    discount INTEGER NOT NULL CHECK (discount >= 0),
    total INTEGER GENERATED ALWAYS AS (max(0, subtotal + delivery_fee - discount)) STORED,
    payment_method TEXT,
    payment_status TEXT NOT NULL DEFAULT 'PENDIENTE' CHECK (payment_status IN ('PENDIENTE', 'PARCIAL', 'PAGADO', 'REEMBOLSO_PARCIAL', 'REEMBOLSADO')),
    status TEXT NOT NULL DEFAULT 'BORRADOR' CHECK (status IN ('BORRADOR', 'EN_ESPERA', 'EN_PROCESO', 'ENVIADO', 'COMPLETADO', 'CANCELADO')),
    notes TEXT NOT NULL DEFAULT '',
    checkout_key TEXT,
    customer_name TEXT,
    customer_phone TEXT,
    UNIQUE(customer_id, request_key)
) STRICT;

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
    unit_cost INTEGER NOT NULL CHECK (unit_cost >= 0),
    subtotal INTEGER GENERATED ALWAYS AS (quantity * unit_price) STORED,
    chicken_quarters INTEGER NOT NULL CHECK (chicken_quarters >= 0)
) STRICT;

CREATE TABLE IF NOT EXISTS order_history (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    old_status TEXT,
    new_status TEXT NOT NULL,
    changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actor TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS cancellations (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    cancelled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL CHECK (actor IN ('cliente', 'administrador')),
    order_value INTEGER NOT NULL CHECK (order_value >= 0),
    incurred_cost INTEGER NOT NULL CHECK (incurred_cost >= 0),
    refunded INTEGER NOT NULL CHECK (refunded BETWEEN 0 AND order_value)
) STRICT;

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0)
) STRICT;

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    method TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0),
    status TEXT NOT NULL CHECK (status IN ('PENDIENTE', 'RECIBIDO', 'RECHAZADO')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE INDEX IF NOT EXISTS order_items_by_order ON order_items(order_id);
CREATE INDEX IF NOT EXISTS order_history_by_order ON order_history(order_id);
CREATE INDEX IF NOT EXISTS payments_by_order ON payments(order_id);

CREATE TABLE IF NOT EXISTS cancellation_requests (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    reason TEXT NOT NULL,
    requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'PENDIENTE' CHECK (status IN ('PENDIENTE', 'APROBADA')),
    resolved_at TEXT,
    resolved_by TEXT
) STRICT;
