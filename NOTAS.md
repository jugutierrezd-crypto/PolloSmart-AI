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

## 2026-12-07 · Bloque 1: resumen y pago claros (terminado, sin commit)

- Pago: dos opciones explicadas («Efectivo: pagás al recibir», «Transferencia: te damos los datos y enviás el comprobante»), botones «Pagar en efectivo / Pagar por transferencia» y la nota «Tu pedido queda registrado; el pago se confirma cuando el restaurante lo reciba».
- Resumen: productos, subtotal, domicilio, descuento (siempre), «💰 TOTAL A PAGAR», datos y método legible. Botones Confirmar / Cambiar (método de pago, productos, datos de entrega, volver al resumen) / Cancelar.
- Confirmación: indica cuánto pagar y cómo; con transferencia muestra `POLLOSMART_TRANSFER_INFO` o un texto genérico si no está configurada (el bot avisa en el registro al arrancar).
- Archivos: `app/telegram_bot/{messages,conversations,main}.py`, `app/services/customer_orders.py` (el resumen incluye `payment_method`), README, CLAUDE.md, `tests/test_checkout_payment.py` (35 pruebas nuevas) y textos esperados en `tests/test_customer_bot.py` y `tests/qa/test_bot_flow.py`.
- Suite: 349 pasadas, 52 subpruebas.
- Limitación: el bot solo recibe texto; no puede recibir la foto del comprobante.
- B-E3 («Puedes» en productos) ya está resuelto en `3790342`.

Commits: `9e294ac`, `bd66205`.

## 2026-12-07 · Bloque 2: seguimiento del pedido (terminado, sin commit)

- `/estado`, el botón de estado y frases como «¿cómo va mi pedido?», «¿dónde está mi pedido?», «¿cuándo llega?», «seguimiento» o «estado» muestran un mensaje propio por estado, el pago (pendiente / recibido en parte / recibido) y la solicitud de cancelación si existe. Botones: Actualizar, Mis pedidos, Inicio.
- Sin número: muestra el pedido en curso más reciente (o el último); con varios en curso ofrece botones para los demás.
- La confirmación trae el botón «📦 Ver estado».
- Consultar no agrega avisos; los avisos automáticos ya eran únicos por pedido y estado (`event_key`).
- Archivos: `app/telegram_bot/{messages,conversations}.py`, `tests/test_order_tracking.py` (33 pruebas), texto esperado en `tests/qa/test_bot_flow.py`.
- Suite: 382 pasadas, 52 subpruebas.
- Detalle: si el cliente pregunta el estado en medio del formulario de compra, el bot pide el dato del formulario (no guarda la frase).

Commit: `747511b`.

## 2026-12-07 · Bloque 3: panel (terminado, sin commit)

- Pago: tarjetas y detalle muestran «💳 Eligió: X · ⏳ Pago pendiente / ✅ Pago recibido» (texto, no solo color). Las fórmulas de `analytics.py` no cambiaron (probado).
- Alertas: Inicio muestra «🆕 N pedidos nuevos esperan que los aceptes» (`new_order_count`, en espera sin pasar el umbral); los demorados siguen saliendo de `attention_orders`.
- Agotado: etiqueta «Agotado · no aparece en el bot» y botón rápido «Marcar agotado / Volver a ofrecer» en cada tarjeta (`Catalog.update_product`). El bot responde «😔 Por ahora se nos agotó X…» al escribirlo o tocar un botón viejo, y el carrito con un producto agotado no deja finalizar.
- Móvil: sin CSS propio; Streamlit apila las columnas. La verificación a 375 px sigue siendo manual.
- Archivos: `dashboard/views/{orders,home,products}.py`, `dashboard/order_queries.py`, `app/services/customer_orders.py`, `app/tools/customer_tools.py`, `app/telegram_bot/conversations.py`; pruebas `tests/test_dashboard_block3.py` (20) y `tests/test_sold_out_bot.py` (13); textos esperados en `test_customer_bot.py` y `test_dashboard_catalog.py`.
- Suite: 415 pasadas, 52 subpruebas.
- Observación previa (no de este bloque): escribir solo el nombre de un producto («pollo entero», sin número ni verbo) no lo agrega; el bot responde el mensaje de seguridad.

Commits: `ea36780`, `5949dfd`, `ebe18a1`.

## 2026-12-07 · Bloque 4: datos de ejemplo y simulación de un mes (terminado, sin commit)

- `scripts/seed_demo.py`: base FICTICIA con `--days` (30), `--seed` (2026), `--end`, pedidos por día (lun-jue / vie-dom), clientes, gastos. Usa `CustomerOrders` (como el bot) y `Restaurant` (como el panel) y luego corre las horas. Se niega con `data/pollosmart.sqlite3`, con cualquier `pollosmart.sqlite3` y con bases que no sean ficticias; `--replace` solo recrea una demo. Avisos de Telegram marcados como enviados.
- `scripts/verify_demo.py`: recalcula con SQL propio ventas, costos, gastos, costos de cancelación, pagos, utilidad bruta/neta, margen y ventas por categoría, y los compara con el panel; revisa estados, pagos, paginación, búsqueda, alertas, CSV y tiempos.
- Base del mes: `data/pollosmart-demo.sqlite3` (717 pedidos, 2026-11-08 a 2026-12-07). Panel = recálculo en todo; reporte del mes 20 ms. `docs/dashboard/benchmark.py` sin problemas.
- Errores: ninguno del panel. Se corrigió en el propio script el arriendo duplicado (ahora solo el día 1).
- Pruebas: `tests/test_seed_demo.py` (26). Suite: 441 pasadas, 52 subpruebas.
- Hallazgo importante: el panel no tiene cómo registrar un pago recibido (`register_payment` no se usa en `dashboard/`); en uso real los pedidos quedan «Pago pendiente».

Comandos: `python -m scripts.seed_demo --db data/pollosmart-demo.sqlite3 --replace`, `python -m scripts.verify_demo --db data/pollosmart-demo.sqlite3`.
Commit: `8256470`.

## 2026-12-07 · Bloque 5: QA final (terminado)

- `tests/qa/test_final_qa.py`: 105 pruebas y 91 subpruebas (subtests nativos de pytest 9, sin plugin). Cubre checkout y pago, doble confirmación, seguimiento, matriz de transiciones, cancelaciones por estado, avisos (únicos, ordenados, reintentos), pagos pendiente/parcial/recibido/reembolso, bordes (vacíos, 500/501 caracteres, cantidades 0/1/99/100/enormes, tildes, emojis, SQL), agotados, panel con AppTest y la base del mes (panel = recálculo, semanas = mes, repetible, rendimiento, alertas).
- E-1: `/estado 9999999999999999999` (más allá del límite de SQLite) daba el error genérico; ahora «No encontré ese pedido entre tus pedidos.» (`customer_orders.owner`). 4 pruebas `test_e1_*`. Un ciclo; sin fallos pendientes.
- Dos fallos iniciales eran de las pruebas (emoji compuesto y clientes repetidos), no del producto.
- Suite: 546 pasadas, 143 subpruebas, 0 fallas (≈4 min).
- Commits: fix E-1 y pruebas QA.

Repetir: `python -m pytest -q` (todo), `python -m pytest tests/qa -m qa -q` (QA).
Commits: `2be8663`, `7805b70`.

## 2026-12-07 · Bloque 6: README y cierre (terminado)

- README reescrito: qué es, componentes, instalación, variables (sin valores reales), panel, bot, base de demostración, pruebas, uso, estados, finanzas (fórmulas sin cambios), modo inteligente, estructura, «Estado actual» y lugares para capturas.

### Pendiente general
- ~~Registrar pagos recibidos desde el panel~~: hecho (ver abajo).
- Recibir el comprobante de transferencia (el bot solo procesa texto).
- ~~Unificar nombres de estado panel/bot~~: hecho (ver abajo).
- Responder el estado si el cliente lo pregunta en medio del formulario de compra.
- Agregar un producto escribiendo solo su nombre («pollo entero», sin número ni verbo).
- Verificación manual: bot real en Telegram y panel en celular (375 px). Nunca hice `git push`.

## 2026-12-07 · Registrar pagos recibidos en el panel (terminado)

- Detalle del pedido (Pedidos e Historial): «Pago recibido» con lo recibido y el saldo, y un formulario con método (por defecto el elegido por el cliente), monto (por defecto el saldo, sin superarlo) y confirmación. Usa `Restaurant.register_payment` con estado RECIBIDO; no cobra nada. No aparece en borradores ni cancelados; con saldo 0 dice «ya está pagado».
- Dos pestañas sobre el mismo pedido: al recargar, el formulario sigue el saldo real y no duplica el pago.
- Fórmulas sin cambios: suma a «Pagos recibidos», no a ventas (probado).
- Pruebas: `tests/test_dashboard_payments.py` (13). Suite: 559 pasadas, 143 subpruebas.

## 2026-12-07 · Nombres de estado unificados (terminado)

- Fuente única `app/order_states.py`: Sin confirmar, En espera, En preparación, En camino, Entregado, Cancelado (los del bot). El panel los usa en tablero, detalle, historial de cambios, filtros y estadísticas; botones «Iniciar preparación», «Marcar en camino», «Marcar como entregado». Códigos internos y fórmulas sin cambios.
- Pruebas: `tests/test_state_names.py` (12), incluida una guarda contra nombres viejos en el código. Se actualizaron 9 textos esperados en 3 archivos de pruebas del panel. Suite: 571 pasadas, 143 subpruebas.

## 2026-12-07 · Cierre de pendientes del bot (terminado)

- «pollo entero» (solo el nombre) agrega una unidad; si es ambiguo pregunta; si está agotado lo explica.
- «¿cómo va mi pedido?» en medio de la compra responde el estado y repite el paso pendiente (datos, pago, cambio de pago o resumen) sin guardar la frase.
- Fotos y archivos: el bot explica que no puede recibirlos y que el comprobante se envía al restaurante (`handle_attachment`). No se almacenan.
- Pruebas: `tests/test_bot_extras.py` (24); se actualizaron 2 expectativas (estado a mitad de compra y lista de handlers). Suite: 594 pasadas, 143 subpruebas.

### Pendiente real (necesita decisión o persona)
- Guardar comprobantes (dónde, cuánto tiempo, privacidad).
- ~~Textos de Estadísticas~~: hecho (ver abajo).
- Agente administrativo (vista Asistente IA).
- Verificación manual: bot real en Telegram y panel en celular (375 px). `git push` pendiente (lo hacés vos).

## 2026-12-08 · Textos del panel alineados con «Entregado» (terminado)

- Decisión: «Ventas completadas» se mantiene (término financiero). Los textos que nombran el estado del pedido pasan a «entregados», «en camino» y «fecha de entrega» (panel, guía de `analytics.py` y README). Fórmulas sin cambios.
- Pruebas: 2 nuevas en `tests/test_state_names.py` (guarda contra los textos viejos); 2 expectativas actualizadas. Suite: 596 pasadas, 143 subpruebas.

## Rama feat/cobranza (2026-12-08)

- `f77fc5e` Filtro «Solo con pago pendiente» en Pedidos e Historial; arreglo del modo pausado, que perdía los datos de pago.
- `269471a` Comprobantes de transferencia: foto o PDF por el chat → pedido pendiente del cliente (o el número del texto), copia al chat `POLLOSMART_RECEIPTS_CHAT_ID`, «📎 Comprobante recibido» en el panel. Esquema v4 (`payment_receipts`) con copia `.bak` al migrar desde v3.
- `c02e9d5` Cobranza pendiente en Estadísticas: por método, por día, entregados sin cobrar y CSV sin datos personales.
- Suite: 654 pruebas y 143 subpruebas. PR #2 abierto.
- Pendiente: probar con el bot real (enviar foto y PDF) y configurar el chat del restaurante.

## Rama feat/estados-enviado · Bloque 1 (2026-12-09, sin commit)

- «Enviado» es el último estado (`BORRADOR → EN_ESPERA → EN_PROCESO → ENVIADO`). Se eliminó `COMPLETADO` y el aviso de entrega; el nombre «En camino» pasó a «Enviado».
- Ventas, utilidad y cobranza usan `ENVIADO` con fecha de envío (las fórmulas no cambian). `ENVIADO` salió de los estados activos; el bot ya no acepta cancelar un pedido enviado.
- Migración v5 (`app/database/sqlite.py`): respaldo previo, los `COMPLETADO` pasan a `ENVIADO` conservando su fecha de cierre, se borran los avisos de entrega sin enviar y se reconstruye `orders` sin `COMPLETADO` en el CHECK. Solo probada en bases temporales.
- Pruebas: `tests/test_estado_enviado.py` (5). Se actualizaron 3 pruebas de versión (4→5, «futura» 5→6) y unas 30 que usaban `COMPLETADO`. Suite: 653 pasadas, 133 subpruebas.

## 2026-12-10 · Unión de main (IA) en feat/estados-enviado

- README: único conflicto (tabla de componentes) resuelto con las filas de ambas ramas; esquema v5.
- La IA de main seguía consultando `COMPLETADO`: ventas por día, resumen mensual y pronóstico de ventas daban cero. Ahora usan `ENVIADO` (`ml_mining.py`, `mining_assistant.py`). Prueba nueva en `tests/test_estado_enviado.py`.
- Prueba de finanzas: usaba la fecha del sistema y los informes agrupan por día de Bogotá; fallaba entre las 00:00 y las 05:00 UTC. El cálculo ya contaba `ENVIADO` como venta; solo cambió la prueba.
- `build_knowledge_pdf.py` y el PDF: estados nuevos y cancelación según el código (En preparación = solicitud; Enviado = no se cancela desde el bot).
- `CLAUDE.md`: estados, esquema v5 y regla de cancelación (decía que `ENVIADO` creaba una solicitud; el código la rechaza).
- Suite: 674 pasadas, 133 subpruebas (≈10 min), con red externa y puerto de Ollama bloqueados desde Python: no hubo intentos.

Decisiones conservadoras:

- La lógica de la IA no se tocó, salvo el nombre del estado en consultas y descripciones. Las claves `completed_*` quedan igual.
- «Ventas completadas» se mantiene como término financiero.
- `COMPLETADO` queda solo en la migración, en `tests/schema_v1.sql` y en las pruebas que lo vigilan. Las maquetas de `design/` son históricas y no se editaron.

Pendiente:

- Índice ChromaDB: no se reconstruyó (necesita Ollama). Se rehace solo en el primer uso del modo `rag` porque cambió el PDF. Con Ollama y `nomic-embed-text` ya disponibles, arrancar el bot y enviarle una consulta libre, por ejemplo «¿qué horarios tienen?»: `POLLOSMART_AI_MODE=rag python -m app.telegram_bot.main` (con `POLLOSMART_DB` de prueba y el token).
- Guardrails (visto al leer el código, sin probar con un modelo real); acordarlo con quien hizo la IA:
  - En modo `rag` conversacional el modelo agrega y quita productos del borrador sin botón. Contradice `CLAUDE.md` («The model may only propose…») y el README («ni modifica el carrito sin botón de confirmación»).
  - En ese modo el texto libre va primero al modelo; si responde «fuera de tema», no se prueban las reglas y sale el mensaje de seguridad.
  - `KnowledgeBase.ensure_ready` borra completa la carpeta `POLLOSMART_CHROMA_DIR` al reconstruir: no apuntarla a una carpeta con otras cosas.

## Rama feat/ia-guardrails (2026-12-10, modo desatendido)

### Fase 0: inspección
- Texto del cliente: `handlers` → `CustomerConversation.respond` → comandos y formulario (sin IA) → `natural()`.
- En `natural()`: reglas de estado/cancelación → `conversational()` (RAG, `converse`) → reglas de productos → `interpret`.
- Texto del administrador: `dashboard/views/assistant.py` → `AdminMiningAssistant.ask`.
- Prompt del sistema: `agentic_rag.py` (dos), `openai_compatible.py` y `mining_assistant.py`.
- Herramientas: las ejecuta `AgentExecutor` (6 del cliente, 5 del administrador, todas sin escribir en la base).
- Los productos que el modelo «agrega» los aplica `conversational()` al borrador.
- Respuesta: `Reply` en Telegram; en el panel, texto y «Evidencia consultada».
- Skills: existía `app/skills/customer/*.json` (7 temas); no había carpeta del administrador.
- Línea base: 674 pruebas y 133 subpruebas, 0 fallos, con red externa y Ollama bloqueados.
