# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

PolloSmart AI: a Spanish-language Telegram ordering bot plus a local Streamlit admin dashboard, both sharing one SQLite database. User-facing text, docs and commit context are in Spanish (rioplatense "vos" forms in README).

## Commands

Python 3.12, from the repo root:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q                                   # full offline suite
python -m pytest tests/test_dashboard.py -q           # one file
python -m pytest tests/test_dashboard.py -k "name" -q # one test
export POLLOSMART_DB="$PWD/data/pollosmart-telegram-test.sqlite3"
python -m app.database.sqlite [--db PATH]             # create/migrate schema to v5 (backs up v1–v4 first)
python -m dashboard.auth                              # generate POLLOSMART_ADMIN_PASSWORD_HASH
streamlit run dashboard/main.py --server.address 127.0.0.1
python -m app.telegram_bot.main                       # needs TELEGRAM_BOT_TOKEN
PYTHONPATH=. python docs/dashboard/benchmark.py       # dashboard query latency on synthetic DB
```

No linter is configured. No dotenv loading: config comes only from env vars (`POLLOSMART_DB`, default `data/pollosmart.sqlite3`; `POLLOSMART_DELIVERY_FEE`; `POLLOSMART_AI_MODE=deterministic|intelligent`, `POLLOSMART_AI_ENDPOINT`, `POLLOSMART_AI_MODEL`, `POLLOSMART_AI_KEY`; `POLLOSMART_AI_MAX_STEPS|MAX_TOKENS|CONTEXT|TIMEOUT|MIN_FREE_MB|THREADS` (local model limits, see `docs/rendimiento.md`); `POLLOSMART_ADMIN_PASSWORD_HASH`; `POLLOSMART_SHOW_STATISTICS` (shows the Statistics page, hidden by default); `POLLOSMART_TRANSFER_INFO` (optional bank details shown after a transfer order); `POLLOSMART_RECEIPTS_CHAT_ID` (optional restaurant chat that receives copies of transfer receipts); `TELEGRAM_BOT_TOKEN`). Tests use temporary SQLite and mocks; they must never contact Telegram or an AI provider. Never run `prueba_telegram.py` (untracked) or use `data/pollosmart.sqlite3` for testing.

## Architecture

Two processes, one SQLite file (`app/database/sqlite.py`: `transaction()` context manager, `initialize()`, versioned migrations; schema in `schema.sql` + `migration_admin.sql` (v3) + `migration_receipts.sql` (v4, `payment_receipts`: Telegram file references only; v5 drops the old delivered state, step in `sqlite.py`); `tests/schema_v1.sql` is the legacy fixture).

- **Bot path**: `app/telegram_bot/` (polling, handlers, keyboards, conversation) → `app/tools/customer_tools.py` (validated operations bound to the Telegram user ID — the ID always comes from the Telegram update, never from text or callback data) → `app/services/customer_orders.py` / `restaurant.py` (business rules + ownership inside SQLite transactions). `Restaurant` is a trusted internal interface; never expose it to the bot.
- **AI layer (optional)**: `app/agents/customer/provider.py` defines `IntentProvider` and intent validation; `openai_compatible.py` is the Chat Completions transport. In `intelligent` mode the model may only propose show-menu/help/cart or a product+quantity button; in `rag` mode it also sees the draft and may add products the customer named. It never confirms, cancels or changes prices. Guardrails (`app/agents/guardrails/`, `app/skills/guardrails/`) classify input before any model call, filter its output and build admin answers/charts from tool data only; keep both in place (see README «Guardrails de la IA»; tests in `tests/guardrails/`). Any failure falls back to rule mode. Every Ollama call goes through `app/agents/runtime.py` (one call at a time per process, memory check, deadline); clear admin questions (`app/agents/admin/router.py`) and simple bot questions skip the model. `app/skills/customer/*.json` provide per-topic messages (deterministic mode) and instructions (intelligent mode).
- **Notifications**: state changes and their event are committed in the same transaction into a persistent outbox; `app/telegram_bot/outbox.py` delivers with retries, ordered per order.
- **Dashboard**: `dashboard/main.py` handles auth (password hash, 1-hour session, DB not opened before auth) and routing with lazy view imports; views in `dashboard/views/` (home, orders, products, reports); `dashboard/order_queries.py` holds paginated/bounded order SQL; `dashboard/ui.py` holds auto-refresh (`st.fragment`, 20 s) and widget-preservation helpers. `app/services/catalog.py` and `analytics.py` serve the dashboard over the same DB.

## Domain invariants

- States: `BORRADOR → EN_ESPERA → EN_PROCESO → ENVIADO` (`ENVIADO` is final and counts as the sale). Customer confirmation only reaches `EN_ESPERA`; later transitions are admin-only. Drafts are not sales.
- Cancellation rules depend on state (see README table); `EN_PROCESO` creates a `cancellation_requests` row instead of cancelling. Sent orders cannot be cancelled from the bot or the dashboard (a request left from before can only be rejected).
- Prices/totals always come from catalog and services, stored per line; never from user or model text. Only a payment *preference* is stored — no payment is charged or simulated.
- Confirmation is idempotent via an atomic confirmation key.
- Finance formulas (sales by completion date in Bogotá time, profit, cancellation rate, etc.) are defined in README "Finanzas e historial"; keep them consistent with `analytics.py`.
- CSV export excludes order/customer IDs, phone, address and free text.

## Design

UI design tokens and rules live in `design/system.md` (palette mirrors `.streamlit/config.toml`; prefer native Streamlit controls, visible text for states, accessible contrast). `design/*/` holds HTML mockups and handoff JSON; `docs/dashboard/audit.md` records dashboard UX/perf audit findings.
