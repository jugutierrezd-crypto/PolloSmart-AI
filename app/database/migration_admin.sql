-- Add rejection metadata without rebuilding v2's constrained request table.
ALTER TABLE cancellation_requests ADD COLUMN rejected_at TEXT;
ALTER TABLE cancellation_requests ADD COLUMN rejected_by TEXT;

CREATE TABLE telegram_outbox (
    id INTEGER PRIMARY KEY,
    event_key TEXT NOT NULL UNIQUE,
    event TEXT NOT NULL,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    chat_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    claim_token TEXT,
    claim_until INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at INTEGER,
    delivery_status TEXT GENERATED ALWAYS AS (CASE
        WHEN sent_at IS NOT NULL THEN 'ENVIADA'
        WHEN claim_token IS NOT NULL THEN 'EN_ENVIO'
        WHEN attempts > 0 THEN 'REINTENTO'
        ELSE 'PENDIENTE' END) VIRTUAL
) STRICT;

CREATE INDEX telegram_outbox_pending ON telegram_outbox(order_id, id) WHERE sent_at IS NULL;

-- Repair only a still-current v2 downgrade with positive checkout evidence.
-- An initial EN_ESPERA row with no old state does not prove confirmation.
CREATE TEMP TABLE v3_confirmed (id INTEGER PRIMARY KEY);
INSERT INTO v3_confirmed
SELECT o.id FROM orders o JOIN order_history downgrade ON downgrade.id = (
    SELECT max(id) FROM order_history WHERE order_id = o.id
)
WHERE o.status = 'BORRADOR' AND o.payment_status = 'PENDIENTE'
  AND downgrade.old_status = 'EN_ESPERA' AND downgrade.new_status = 'BORRADOR'
  AND downgrade.actor = 'migracion_v2'
  AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.order_id = o.id AND p.status = 'RECIBIDO')
  AND (nullif(trim(o.checkout_key), '') IS NOT NULL OR EXISTS (
      SELECT 1 FROM order_history h WHERE h.order_id = o.id AND h.id < downgrade.id
        AND h.old_status = 'BORRADOR' AND h.new_status = 'EN_ESPERA'
  ));

UPDATE orders SET status = 'EN_ESPERA' WHERE id IN (SELECT id FROM v3_confirmed);
INSERT INTO order_history (order_id, old_status, new_status, actor)
SELECT id, 'BORRADOR', 'EN_ESPERA', 'migracion_v3' FROM v3_confirmed;
