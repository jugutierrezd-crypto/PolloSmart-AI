-- v4: transfer receipts sent by customers through Telegram. Only Telegram's file reference is stored,
-- never the image, and the bot can copy it to the restaurant's chat.
CREATE TABLE IF NOT EXISTS payment_receipts (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    file_id TEXT NOT NULL,
    file_unique_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('foto', 'documento')),
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    forwarded_at TEXT,
    UNIQUE (order_id, file_unique_id)
) STRICT;
CREATE INDEX IF NOT EXISTS payment_receipts_by_order ON payment_receipts(order_id);
