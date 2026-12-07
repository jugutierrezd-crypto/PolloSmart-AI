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

## Guidance and verification

Apply NN/g visibility, recognition rather than recall, error prevention and progressive disclosure; Hostinger's emphasis on coherent, responsive pages; and WCAG 2.2 contrast, reflow, visible keyboard focus and target size. Prefer Streamlit-native controls, forms, and fragments over custom widgets. Browser Core Web Vitals (LCP, INP, CLS) are distinct from server-side Python and SQLite timings; the latter cannot establish a Web Vitals claim.
