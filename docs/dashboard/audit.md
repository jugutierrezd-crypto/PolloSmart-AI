# Dashboard baseline audit

Pre-redesign revision: `97359d5`. The audit, screenshot and original benchmark were recorded in `d335c33`. All measurements use synthetic data only.

| Surface | Observed issue | Design response |
|---|---|---|
| `dashboard/main.py` | Seven equally prominent routes; home and finance are close duplicates. | Six main routes and secondary session/settings actions. |
| `dashboard/views/orders.py` | Five board states, including terminal states, share date and page controls; the next action is hidden behind detail. | Make the three active states prominent; preserve terminal/browse flows in history and disclose private details on request. |
| `dashboard/views/products.py` | A table and an edit form compete for the same space. | Provide visual browsing and compact management with deliberate edit actions. |
| `dashboard/views/reports.py` | Home and reports expose too many metrics at once. The default range calls two reports, even for today. | Four home indicators; separate sales, cash, expenses and cancellation analyses. |
| `app/services/analytics.py` | Reports scan whole tables and filter dates in Python; legacy records need local-time fallback semantics. | Profile aggregates and preserve Bogotá date boundaries, status history and historical line-item snapshots. |
| `dashboard/order_queries.py` | Board repeats offset queries and confirmation subqueries per column. | Benchmark on synthetic data; page history and avoid fetching private details for board cards. |
| `app/database/sqlite.py` | Full authenticated reruns initialize and take a write lock even for an already initialized database. | Measure the ready-schema path separately; preserve existing migration checks. |

## Baseline provenance

- **Original pre-redesign run:** recorded in the audit at `d335c33`; local Python 3.12.3 and SQLite 3.45.1. `python -m pytest -q` reported 45 tests and 9 subtests in 11.67 s.
- **Later Block 1 revalidation:** recorded separately in `odd/tasks/dashboard-ux-ui.md` (L2) under T1; pytest reported 45 tests and 9 subtests in 10.95 s. L2 records the 10,000-order timings but does not independently record the checkout, host/load, runtime versions or run timestamp.

| Legacy workload | Original median / p95 | Revalidation median / p95 |
|---|---:|---:|
| Active first page | 11.32 / 14.03 ms | 18.37 / 24.01 ms |
| Active search without a match | 3.36 / 4.55 ms | 5.84 / 9.75 ms |
| Analytics report for today | 136.16 / 217.02 ms | 212.04 / 229.26 ms |

The records are separate observations, not a controlled before/after comparison. They do not establish a speed change. Test-suite wall time is not query latency.

## Follow-up benchmark

`PYTHONPATH=. python docs/dashboard/benchmark.py` preserves the three legacy workloads and adds a separate **Active board refresh (three columns, first page)** measurement. Both use the same isolated temporary SQLite database with exactly 5,000 waiting and 5,000 completed synthetic orders, and 25 timed iterations after one warmup. The board measurement times three first-page queries together (`active_board=True`, 12 cards per column); the preparing and sent columns are empty in this fixture. This measures only the query path, not a Streamlit rerun or browser render. Use the original benchmark from `d335c33` when measuring a checkout without board mode.

The Block 1 follow-up run used Python 3.12.3 and SQLite 3.45.1:

| Workload | Median / p95 |
|---|---:|
| Legacy active first page | 17.56 / 20.58 ms |
| Legacy active search without a match | 5.15 / 7.45 ms |
| Analytics report for today | 190.65 / 276.75 ms |
| Active board refresh | 16.88 / 21.09 ms |

The board result covers a different workload and is not a speed comparison with the legacy first page.

[Previous home screen at 1,366 px](before-home.png), captured in Firefox with an empty synthetic database after login.

## T5 unit 1 — controlled synthetic reference

**Not yet an improvement claim.** This is the pre-optimization reference for the current dashboard, not a paired before/after result. It does not measure or change Asistente IA. No production code, schema, or indexes changed.

- **Provenance:** local run on 2026-12-07 UTC, Linux x86_64, Python 3.12.3 and SQLite 3.45.1, from `feat/dashboard-ux-ui` at `48c3629` plus the unit 1 harness. Reproduce with `PYTHONPATH=. .venv/bin/python docs/dashboard/benchmark.py`. Machine load was not controlled. To compare after a production change, run this same harness on both revisions with the same runtime and machine/load conditions; keep fixture and workload labels paired.
- **Method:** separate temporary SQLite databases, fixed UTC timestamps, one warmup and 25 timed iterations per workload. p95 is the 24th sorted timed sample (nearest rank). Fixture creation, result validation, and query-plan collection are outside the timer. Timings include Python/SQLite work but exclude Streamlit widgets, browser rendering, and network. No real customer data, shared cache, or CSV file is used.
- **Legacy fixture:** retains the 5,000 waiting / 5,000 completed distribution, single timestamp (now fixed), historical workload definitions and output labels. The earlier observations above are unchanged; the legacy and mixed results below are not interchangeable.
- **Mixed fixture:** 10,000 orders across ten Bogotá dates (2025-01-01–10), with 5,000 waiting, 50 preparing, 50 sent, 2,500 completed, and 2,400 cancelled. Every order has an item and status history; cancelled orders also have cancellation records. Payments and expenses are not populated. All three active lanes have a populated 12-card first page. The ID hit and name miss each query the waiting lane. History filters to the two terminal states, uses 12 rows per page, and page 400 uses offset 4,788 of 4,900 rows.
- **Other mixed probes:** attention uses a fixed clock and 30-minute threshold, validates all 5,000 overdue IDs, and renders no widgets. Ready-schema `initialize()` is uncontended. The separate lock probe holds a competing `BEGIN IMMEDIATE`, shortens SQLite's busy timeout to 50 ms for the challenged connection, and requires `SQLITE_BUSY`; elapsed time includes lock setup and Python overhead and need not equal the busy timeout. Statistics measures the data work only: one report for Jan 10, then Jan 10 plus the equal-length prior period (Jan 9) with comparison on. History CSV validation checks all 4,900 rows against the exact date/state/amount projection, excluding IDs, contact fields, and free text.

| Workload | Median / p95 (ms) |
|---|---:|
| Legacy active first page | 24.44 / 29.19 |
| Legacy active search without a match | 7.38 / 11.18 |
| Legacy today report | 130.82 / 291.85 |
| Legacy active board refresh (three columns, first page) | 8.81 / 10.76 |
| Mixed active first page (three lanes) | 10.95 / 12.81 |
| Mixed active ID hit | 2.13 / 2.93 |
| Mixed active name miss | 10.62 / 12.17 |
| Mixed History page 1 | 4.75 / 5.82 |
| Mixed History page 400 | 19.47 / 21.53 |
| Mixed overdue attention (5,000 orders) | 14.35 / 16.84 |
| Mixed ready initialize | 0.15 / 0.30 |
| Mixed writer-lock initialize (50 ms busy timeout) | 56.91 / 64.30 |
| Mixed Statistics comparison off (1 report) | 77.80 / 80.34 |
| Mixed Statistics comparison on (2 reports) | 157.85 / 172.83 |
| Mixed History CSV (4,900 rows) | 32.96 / 36.04 |

### Query plans and bottlenecks

Plans are collected from the actual bound listing and attention SELECTs, including the page item fetch when present. All primary queries show `SCAN o` and a temporary ORDER BY B-tree on SQLite 3.45.1. Neither the cast-based ID hit nor the folded-name miss uses an order ID lookup; the name miss has no item fetch. Customer and cancellation lookups use rowid, confirmation subqueries use `order_history_by_order`, and nonempty pages use `order_items_by_order`. The active and attention plans each show two correlated confirmation subqueries; History shows one. History page 1 and page 400 have the same plan shape, but page 400 takes roughly four times as long in this run.

The most expensive mixed data path was Statistics: the narrow range still processes orders and related data before Python date filtering, and comparison runs two reports. The contention probe shows initialization can wait/fail despite cheap uncontended calls. CSV scans and filters before serializing; the deep History page adds offset work to the scan/sort. Attention materializes all eligible results; the cost of rendering a button for each was deliberately not measured. These are optimization candidates, not causal timings for individual SQL operators or proof of faster UI.

Focused verification: 6 tests and 4 subtests passed. Full suite: 122 tests and 50 subtests passed. S6 has a reproducible synthetic pre-optimization reference; the paired post-change run remains pending. S7 and S9 constraints were preserved. The existing session-local History CSV snapshot behavior was not changed or certified across databases.

## T5 unit 2 — bounded Home attention queue

Home now shows up to five urgent orders: a short queue intended to fit the overview without displacing its other content. Pending cancellation requests come first, then the oldest qualifying confirmations, with order ID breaking ties. The exact count and first five come from one read snapshot. When there is overflow, **Ver cola de atención en Pedidos** opens **Requieren atención**, an all-dates, paginated view of the same live queue. The first page includes the Home entries so changes in priority cannot hide a newly urgent order. Both lists expose only order ID and reason category; the existing detail screen remains an explicit action.

**Paired run:** 2026-12-07 UTC, Linux x86_64, Python 3.12.3, SQLite 3.45.1, `feat/dashboard-ux-ui` at `48c3629` with the unit 1 harness before and with the unit 2 working-tree changes after. Both runs used `PYTHONPATH=. .venv/bin/python docs/dashboard/benchmark.py`, the same mixed 10,000-order fixture, fixed clock and 30-minute threshold, and one warmup plus 25 timed runs. Machine load was not controlled. The fixture contains 5,000 overdue orders and no pending requests; tests cover mixed priority.

| Mixed Home attention workload | Python result | Median / p95 (ms) |
|---|---|---:|
| Before: full ordered queue | 5,000 rows | 12.88 / 15.04 |
| After: exact total + bounded ordered queue | 5 rows + total 5,000 | 12.90 / 15.61 |

The original unit 1 reading (14.35 / 16.84 ms) is a separate observation. The paired timings do not demonstrate a query speedup. The bounded workload reduces the number of per-order Home buttons for this fixture from 5,000 to five, plus one navigation action; no browser or Streamlit render latency was measured.

**Bound query plans:** Before, SQLite scanned `orders`, looked up cancellation requests by INTEGER PRIMARY KEY, used `order_history_by_order` for two correlated confirmation subqueries, and used a temp B-tree for `ORDER BY`. After, the count scans `orders` with the same cancellation lookup and one indexed confirmation subquery, with no sort. The page query retains the before plan shape and binds `LIMIT`/`OFFSET`. No schema, indexes or caches were added. The database still evaluates the matching set to count it and select its urgent head; the full set no longer crosses into Python on Home refresh.

**Verification:** focused checks passed 7 tests; full suite passed 123 tests and 50 subtests. S6: paired synthetic measurement and no added cache; no speed claim. S7: existing stack, workflows and schema preserved on the feature branch; the attention navigation test verifies unchanged database bytes. S9: Asistente IA was not changed.

## T5 unit 3 — serialized SQLite initialization

The experimental read-only readiness probe was removed. A path identity check could miss a transient replacement during the read-only open; a final generation check could miss a subsequent WAL commit; and the first reader of a clean closed WAL database could leave sidecars behind. There is no lock-free success path. The locked v3 branch reads only the version and now skips loading migration scripts; it does not read application rows or credentials. The existing migration logic, backups, validation and errors are retained. An incomplete database already marked v3 is not repaired.

**Validity boundary:** `BEGIN IMMEDIATE` excludes other SQLite writers on the opened database from the version check through transaction commit. Successful initialization means the database had the supported version at that boundary. It does not guarantee the version after lock release (including the interval before Python returns), and it cannot coordinate raw file replacement of a database in use. A caller needing either stronger guarantee must coordinate externally with writers and path replacements. The corrected path does not leave WAL or SHM files behind in the tested clean, closed WAL case; active WAL users may retain them normally.

**Paired synthetic run:** 2026-12-07 UTC, `feat/dashboard-ux-ui` at `95adeab` plus the unit 3 changes, Python 3.12.3 and SQLite 3.45.1. `PYTHONPATH=. .venv/bin/python docs/dashboard/benchmark.py` ran before removal of the unsafe probe and after correction. Each workload ran one warmup and 25 timed iterations. The ready database has 10,000 synthetic orders. Contested samples include opening the lock holder and taking `BEGIN IMMEDIATE`; the challenged writer uses a 50 ms busy timeout. The separate v2 fixture contains one synthetic product and no orders; migration includes backup, but not fixture creation or validation. Machine load was uncontrolled and higher in the corrected run.

| Workload | Before correction median / p95 (ms) | Corrected median / p95 (ms) |
|---|---:|---:|
| Ready v3, uncontended | 0.25 / 0.30, success | 0.15 / 0.82, success |
| Ready v3, competing writer | 0.31 / 0.35, success via unsafe probe | 60.36 / 65.60, `SQLITE_BUSY` |
| Old v2, competing writer | 58.09 / 65.90, `SQLITE_BUSY` | 56.89 / 64.02, `SQLITE_BUSY` |
| Old v2, uncontended migration with backup | 27.03 / 31.82, success | 43.31 / 53.86, success |

The corrected ready path is still sub-millisecond in the uncontended sample, but there is no claimed speedup. The contested timeout is an intentional correctness trade-off. This does not measure a migration, query, or UI improvement.

**Verification:** The three reconstructed verifier schedules in `tests/test_ready_schema_verifier.py` all failed with the experimental probe and passed with it removed. The v4 file was rejected, the competing WAL commit was blocked immediately before lock release, and clean closed WAL left no sidecars. Concurrent initializers on v1 and v2 each produced exactly one backup without losing data. Focused suite: 39 tests and 9 subtests; full suite: 135 tests and 52 subtests.

**Verdicts:** S6 met for measurement and privacy; the writer-lock optimization was withdrawn, not certified. S7 preserved: existing stack, schema, migration behavior and feature branch. S9 preserved: Asistente IA untouched. **Risk:** Ready initialization can wait or fail behind a writer; external file replacement or mutation after lock release is not covered by SQLite's transaction guarantee.

## Guidance and verification

Apply NN/g visibility, recognition rather than recall, error prevention and progressive disclosure; Hostinger's emphasis on coherent, responsive pages; and WCAG 2.2 contrast, reflow, visible keyboard focus and target size. Prefer Streamlit-native controls, forms, and fragments over custom widgets. Browser Core Web Vitals (LCP, INP, CLS) are distinct from server-side Python and SQLite timings; the latter cannot establish a Web Vitals claim.
