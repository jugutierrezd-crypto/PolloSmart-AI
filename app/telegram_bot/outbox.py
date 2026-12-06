"""Deliver committed events from the existing Telegram application.

Claims serialize delivery per order and expire if a worker dies. Telegram's
sendMessage has no idempotency key: if Telegram accepted a message but the
response or local acknowledgement is lost, a retry can deliver it again.
Event keys prevent duplicate enqueueing, not ambiguous network delivery.
"""
import asyncio
import time
from uuid import uuid4

from app.database.sqlite import transaction

LEASE_SECONDS = 300
SEND_TIMEOUT = 30


def claim(path, now):
    with transaction(path) as db:
        event = db.execute('''SELECT e.* FROM telegram_outbox e
            WHERE e.sent_at IS NULL AND e.next_attempt_at <= ?
              AND (e.claim_until IS NULL OR e.claim_until <= ?)
              AND NOT EXISTS (SELECT 1 FROM telegram_outbox prev WHERE prev.order_id = e.order_id
                              AND prev.id < e.id AND prev.sent_at IS NULL)
            ORDER BY e.id LIMIT 1''', (now, now)).fetchone()
        if event is None:
            return None
        token = uuid4().hex
        db.execute('''UPDATE telegram_outbox SET claim_token = ?, claim_until = ?, attempts = attempts + 1
                      WHERE id = ?''', (token, now + LEASE_SECONDS, event['id']))
        return dict(event, claim_token=token, attempts=event['attempts'] + 1)


def finish(path, event, now, *, sent):
    delay = min(3600, 10 * 2 ** min(event['attempts'] - 1, 9))
    with transaction(path) as db:
        db.execute('''UPDATE telegram_outbox SET sent_at = ?, next_attempt_at = ?,
                      claim_token = NULL, claim_until = NULL WHERE id = ? AND claim_token = ?''',
                   (now if sent else None, now if sent else now + delay, event['id'], event['claim_token']))


async def deliver_pending(path, send_message, *, now=time.time, limit=25):
    """Try a bounded batch; persist backoff, and resume safely after restarts."""
    for _ in range(limit):
        event = await asyncio.to_thread(claim, path, int(now()))
        if event is None:
            return
        try:
            await asyncio.wait_for(send_message(chat_id=event['chat_id'], text=event['message']), SEND_TIMEOUT)
        except Exception:
            # Never log Bot API exceptions; they can carry the token or chat data.
            sent = False
        else:
            sent = True
        await asyncio.to_thread(finish, path, event, int(now()), sent=sent)
