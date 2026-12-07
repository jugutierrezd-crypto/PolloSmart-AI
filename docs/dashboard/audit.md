# Dashboard baseline audit

Baseline: `97359d5`, Python/Streamlit local, SQLite test fixtures only. The original `python -m pytest -q` ran successfully (45 tests and 9 subtests; 11.67 s reported by pytest).

| Surface | Observed issue | Design response |
|---|---|---|
| `dashboard/main.py` | Seven equally prominent routes; home and finance are close duplicates. | Six main routes and secondary session/settings actions. |
| `dashboard/views/orders.py` | Five board states, including terminal states, share date and page controls; the next action is hidden behind detail. | Make the three active states prominent; preserve terminal/browse flows in history and disclose private details on request. |
| `dashboard/views/products.py` | A table and an edit form compete for the same space. | Provide visual browsing and compact management with deliberate edit actions. |
| `dashboard/views/reports.py` | Home and reports expose too many metrics at once. The default range calls two reports, even for today. | Four home indicators; separate sales, cash, expenses and cancellation analyses. |
| `app/services/analytics.py` | Reports scan whole tables and filter dates in Python; legacy records need local-time fallback semantics. | Profile aggregates and preserve Bogotá date boundaries, status history and historical line-item snapshots. |
| `dashboard/order_queries.py` | Board repeats offset queries and confirmation subqueries per column. | Benchmark on synthetic data; page history and avoid fetching private details for board cards. |
| `app/database/sqlite.py` | Full authenticated reruns initialize and take a write lock even for an already initialized database. | Measure the ready-schema path separately; preserve existing migration checks. |

## Measured baseline

`PYTHONPATH=. python docs/dashboard/benchmark.py` uses Python 3.12.3 and SQLite 3.45.1, a temporary database with 5,000 waiting and 5,000 completed orders, and 25 timed iterations after one warmup. These are local server-side measurements, not browser timings.

| Operation | Median | p95 |
|---|---:|---:|
| Active first page | 11.32 ms | 14.03 ms |
| Active search without a match | 3.36 ms | 4.55 ms |
| Analytics report for today | 136.16 ms | 217.02 ms |

[Previous home screen at 1,366 px](before-home.png), captured in Firefox with an empty synthetic database after login.

## Guidance and verification

Apply NN/g visibility, recognition rather than recall, error prevention and progressive disclosure; Hostinger's emphasis on coherent, responsive pages; and WCAG 2.2 contrast, reflow, visible keyboard focus and target size. Prefer Streamlit-native controls, forms, and fragments over custom widgets. Browser Core Web Vitals (LCP, INP, CLS) are distinct from server-side Python and SQLite timings; the latter cannot establish a Web Vitals claim.
