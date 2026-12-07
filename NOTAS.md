# Notas del proyecto

## 2026-12-07 · QA del bot de Telegram y del panel web

Se revisaron el bot, el panel y su conexión por SQLite, los servicios y la cola de avisos (`telegram_outbox`). Se agregaron 174 pruebas en `tests/qa/` con el marcador `qa`, todas con SQLite temporal y Telegram simulado. La suite completa da 314 pasadas (140 existentes y 174 QA).

| Error | Corrección | Commit |
|---|---|---|
| A-E1 | El bot reconoce productos escritos con emojis, signos o plurales en «es» | `e5589ac` |
| A-E2 | «100 pollos enteros» explica el límite de 1 a 99 | `6aad842` |
| A-E3 | «cancelar», «inicio» y «volver» funcionan fuera de la compra; nuevo `/inicio` | `91d31fc` |
| A-E4 | Las cantidades de cualquier longitud explican el límite | `711b46f` |
| B-E1 | La búsqueda por nombre ignora tildes también en Historial | `77ced4a` |
| B-E2 | El bot agrupa categorías escritas distinto en el panel («Pollos», «pollos») | `2d752e5` |

Pruebas: `193e6ca`.

Pendiente:

- B-E3: `dashboard/views/products.py:87,108` usa «Puedes». Corregirlo exige cambiar el texto esperado en `tests/test_dashboard_catalog.py:222`.
- Decidir si los nombres de estado del panel («En proceso», «Enviado», «Completado») deben coincidir con los del bot («En preparación», «En camino», «Entregado»).
- Verificar a mano el bot real en Telegram y el panel en un celular (diseño a 375 px, contraste y foco), que no se cubrieron sin Playwright.

Repetir: `python -m pytest -q` (todo), `python -m pytest tests/qa -m qa -q` (solo QA).
