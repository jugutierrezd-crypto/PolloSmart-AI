# PolloSmart AI

Sistema de pedidos para un restaurante de pollos: un **bot de Telegram** en español donde los clientes arman su pedido, y un **panel web local** (Streamlit) donde el restaurante lo atiende, administra la carta y consulta sus finanzas. Los dos comparten una única base **SQLite**.

El bot funciona por reglas sin proveedor externo por defecto, e incluye un modo **Agentic RAG local** (`POLLOSMART_AI_MODE=rag` con Ollama + ChromaDB) para responder consultas libres sobre políticas y recomendaciones usando siempre precios vivos de SQLite. El panel incluye un **Asistente IA conversacional de minería de datos** (pronóstico de demanda, segmentación PCA + K-Means y patrones de compra).

> 📷 **Captura pendiente:** conversación del bot (carta → resumen → confirmación).
> 📷 **Captura pendiente:** panel, página Inicio con alertas de pedidos.
> 📷 **Captura pendiente:** panel, Asistente IA con una gráfica.

## Componentes

| Componente | Qué hace | Dónde |
|---|---|---|
| Bot de Telegram | Carta por categorías, carrito, datos de entrega, resumen con total, elección de pago, confirmación, seguimiento y cancelaciones. | `app/telegram_bot/`, `app/tools/`, `app/services/customer_orders.py` |
| Panel web | Inicio con alertas, tablero de pedidos, historial, productos (con agotados), gastos, CSV y **Asistente IA** conversacional sobre ventas, finanzas, cobranza y minería de datos. La página Estadísticas se activa con `POLLOSMART_SHOW_STATISTICS`. Acceso con contraseña. | `dashboard/`, `app/agents/admin/` |
| SQLite | Catálogo, clientes, pedidos, historial de estados, pagos, cancelaciones, gastos y cola de avisos de Telegram. Esquema versionado (v5). | `app/database/` |
| Servicios y ML | Reglas de negocio compartidas (pedidos, catálogo, finanzas, avisos) y motor de minería de datos (`Ridge`, `PCA + K-Means`, *market basket* y anomalías). | `app/services/` |
| Agentic RAG | Base documental PDF + índice vectorial ChromaDB + agente *tool-calling* sobre Ollama local. | `app/agents/customer/`, `docs/knowledge/` |

## Instalación

Requisitos: Linux (probado en Ubuntu) y Python 3.12.

```bash
python3 -m venv .venv            # solo la primera vez
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Dependencias: `python-telegram-bot`, `httpx`, `streamlit`, `pandas`, `plotly`, `pytest`, `scikit-learn`, `langchain`, `langchain-ollama`, `langchain-community`, `langchain-chroma`, `chromadb` y `pypdf` (`requirements.txt`).

Para usar los modos locales de IA (Agentic RAG en Telegram y Asistente IA en el panel), instalá **Ollama** y descargá los dos modelos locales:

```bash
ollama serve                           # si no corre como servicio
ollama pull nomic-embed-text           # embeddings externos para ChromaDB
ollama pull qwen2.5:7b                 # LLM local para tool calling en español
```

## Variables de entorno

No se cargan archivos `.env`: exportá las variables en cada terminal. Nunca pongas valores reales en el código, en Git ni en reportes.

| Variable | Uso | Por defecto |
|---|---|---|
| `POLLOSMART_DB` | Ruta de la base SQLite (usá una ruta absoluta y la misma en bot y panel). | `data/pollosmart.sqlite3` |
| `POLLOSMART_ADMIN_PASSWORD_HASH` | Hash de la contraseña del panel (se genera con `python -m dashboard.auth`). | obligatoria para el panel |
| `POLLOSMART_SHOW_STATISTICS` | `1` vuelve a mostrar la página Estadísticas del panel (también `true`, `si`, `on`). Se lee al cargar la página. | apagada |
| `TELEGRAM_BOT_TOKEN` | Token del bot. Solo en la terminal del bot. | obligatoria para el bot |
| `POLLOSMART_DELIVERY_FEE` | Domicilio en COP enteros. | `5000` |
| `POLLOSMART_TRANSFER_INFO` | Datos para transferir que el bot muestra tras un pedido por transferencia (texto, hasta 300 caracteres). Sin ella usa un texto genérico y lo avisa en el registro. | sin definir |
| `POLLOSMART_RECEIPTS_CHAT_ID` | Chat de Telegram del restaurante (un grupo o tu chat con el bot) donde el bot copia los comprobantes de transferencia. Sin ella, el panel igual muestra que llegó un comprobante. | sin definir |
| `POLLOSMART_AI_MODE` | `deterministic` (reglas), `rag` (Agentic RAG local con Ollama + ChromaDB) o `intelligent` (HTTP OpenAI-compatible). | `deterministic` |
| `POLLOSMART_OLLAMA_URL`, `POLLOSMART_OLLAMA_MODEL`, `POLLOSMART_EMBED_MODEL` | Servidor y modelos locales de Ollama para el bot en modo `rag` y el Asistente IA del panel. | `http://127.0.0.1:11434`, `qwen2.5:7b`, `nomic-embed-text` |
| `POLLOSMART_RAG_PDF`, `POLLOSMART_CHROMA_DIR` | PDF de políticas/catálogo y directorio persistente de ChromaDB (modo `rag`). | `docs/knowledge/catalogo_y_politicas.pdf`, `data/chroma_catalogo` |
| `POLLOSMART_AI_ENDPOINT`, `POLLOSMART_AI_MODEL`, `POLLOSMART_AI_KEY` | Solo en modo `intelligent`. | sin definir |
| `POLLOSMART_AI_MAX_STEPS`, `POLLOSMART_AI_MAX_TOKENS`, `POLLOSMART_AI_CONTEXT`, `POLLOSMART_AI_TIMEOUT`, `POLLOSMART_AI_MIN_FREE_MB`, `POLLOSMART_AI_THREADS` | Límites del modelo local: pasos, largo de respuesta, contexto, plazo en segundos, memoria libre mínima y CPUs. Ver [rendimiento](docs/rendimiento.md). | `3`, `384`, `4096`, `60` panel y `35` bot, según el modelo, CPUs menos 2 |

## Cómo correr

### Preparar la base

```bash
source .venv/bin/activate
export POLLOSMART_DB="$PWD/data/pollosmart-telegram-test.sqlite3"
python -m app.database.sqlite        # crea o actualiza a v5; también acepta --db RUTA
```

Si la base es v1, v2, v3 o v4, la actualización guarda antes una copia privada `*.bak`. Protegela: contiene los mismos datos personales. Detené bot y panel antes de actualizar.

### Panel

```bash
python -m dashboard.auth                                   # genera el hash (contraseña de 14+ caracteres)
read -rsp 'Hash administrativo: ' POLLOSMART_ADMIN_PASSWORD_HASH; printf '\n'
export POLLOSMART_ADMIN_PASSWORD_HASH
streamlit run dashboard/main.py --server.address 127.0.0.1
```

Abrí <http://localhost:8501> e ingresá la contraseña (no el hash). La sesión dura una hora y la base no se abre antes de autenticar. Está pensado para un único administrador local: no lo expongas por túnel ni proxy.

### Bot

En otra terminal, con la misma `POLLOSMART_DB`:

```bash
export POLLOSMART_TRANSFER_INFO="Banco · tipo y número de cuenta · titular"   # opcional
read -rsp 'Token de Telegram: ' TELEGRAM_BOT_TOKEN; printf '\n'
export TELEGRAM_BOT_TOKEN
python -m app.telegram_bot.main
unset TELEGRAM_BOT_TOKEN                                   # al detenerlo
```

Usá un solo proceso de polling por token. Si el bot está detenido, los avisos quedan en SQLite y se envían al reiniciarlo.

### Base de demostración (FICTICIA)

Para ver el panel con un mes de datos sin tocar datos reales:

```bash
python -m scripts.seed_demo --db data/pollosmart-demo.sqlite3 [--days 30] [--seed 2026] [--replace]
# Para entrenar/evaluar los modelos de minería de datos (6 meses con tendencia, estacionalidad y 4 perfiles):
python -m scripts.seed_demo --db data/pollosmart-demo-ml.sqlite3 --days 180 --weekday-orders 12 --weekend-orders 22 --customers 80 --profile realistic --replace
python -m scripts.verify_demo --db data/pollosmart-demo-ml.sqlite3
python -m scripts.evaluate_ml_rag --db data/pollosmart-demo-ml.sqlite3 [--live-ollama] [--json-out data/eval_report.json]
export POLLOSMART_DB="$PWD/data/pollosmart-demo-ml.sqlite3"
streamlit run dashboard/main.py --server.address 127.0.0.1
```

`seed_demo.py` crea pedidos con los mismos servicios que el bot y el panel, con más pedidos de viernes a domingo y en horas pico, todos los estados, cancelaciones, pagos recibidos y pendientes, gastos y un producto agotado. Todo dato de persona dice FICTICIO. Se niega a escribir en `data/pollosmart.sqlite3` o en una base con datos no ficticios, y deja los avisos de Telegram marcados como enviados. **No inicies el bot con esta base.** `verify_demo.py` recalcula ventas, utilidad y margen por separado y los compara con el panel.

### Proyecto completo con Ollama (paso a paso)

Corré todo desde la raíz del proyecto, con una terminal para el panel y otra para el bot.

#### a. Requisitos

Ollama instalado y corriendo, los modelos descargados y el entorno virtual activado (ver [Instalación](#instalación)):

```bash
curl http://127.0.0.1:11434          # tiene que responder «Ollama is running»
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
source .venv/bin/activate
```

#### b. Datos de demostración (FICTICIOS)

```bash
python scripts/seed_demo.py --db data/demo-mes.sqlite3 --days 30 --seed 1 --replace
export POLLOSMART_DB="$PWD/data/demo-mes.sqlite3"
```

`--replace` borra y vuelve a crear esa base de demostración.

#### c. Terminal del panel

```bash
source .venv/bin/activate
export POLLOSMART_DB="$PWD/data/demo-mes.sqlite3"
export POLLOSMART_AI_MODE=rag
export POLLOSMART_OLLAMA_MODEL=qwen2.5:3b
export POLLOSMART_EMBED_MODEL=nomic-embed-text
python -m dashboard.auth             # inventá una contraseña de 14+ caracteres y copiá el hash que muestra
read -rsp 'Hash administrativo: ' POLLOSMART_ADMIN_PASSWORD_HASH; printf '\n'
export POLLOSMART_ADMIN_PASSWORD_HASH
streamlit run dashboard/main.py --server.address 127.0.0.1
```

Abrí <http://localhost:8501> e ingresá la contraseña (no el hash). El Asistente IA usa `POLLOSMART_OLLAMA_MODEL`; `POLLOSMART_AI_MODE` y `POLLOSMART_EMBED_MODEL` solo los lee el bot.

#### d. Terminal del bot

No inicies el bot con la base de demostración: usá la base de prueba. Para que el panel muestre los pedidos que entren por el bot, exportá esa misma `POLLOSMART_DB` también en la terminal del panel antes de `streamlit run`.

```bash
source .venv/bin/activate
export POLLOSMART_DB="$PWD/data/pollosmart-telegram-test.sqlite3"
python -m app.database.sqlite        # crea o actualiza la base de prueba
export POLLOSMART_AI_MODE=rag
export POLLOSMART_OLLAMA_MODEL=qwen2.5:3b
export POLLOSMART_EMBED_MODEL=nomic-embed-text
read -rsp 'Token de Telegram: ' TELEGRAM_BOT_TOKEN; printf '\n'   # pegá <tu-token>
export TELEGRAM_BOT_TOKEN
python -m app.telegram_bot.main
unset TELEGRAM_BOT_TOKEN             # al detenerlo
```

#### e. Modo sin IA

En el bot, es el modo por defecto:

```bash
export POLLOSMART_AI_MODE=deterministic
```

El panel no lee esa variable: las preguntas claras sobre ventas, gastos, cobranza o productos nunca usan el modelo, y para que las abiertas tampoco lo llamen podés exigir una memoria que no existe:

```bash
export POLLOSMART_AI_MIN_FREE_MB=1000000     # `unset POLLOSMART_AI_MIN_FREE_MB` para volver a usar la IA
```

#### f. Comprobar que usa Ollama

Hacé una pregunta abierta («¿Cómo va el negocio?» en el panel, «¿Qué me recomendás para 4 personas?» en el bot) y, mientras responde, corré en otra terminal:

```bash
ollama ps                            # tiene que aparecer qwen2.5:3b
```

Las preguntas claras (ventas o cobranza en el panel; carta, precios u horarios en el bot) se responden sin modelo, así que no sirven para esta prueba.

#### g. Si sale «poca memoria libre»

El panel dice «Hay poca memoria libre en el equipo, así que por ahora respondo sin IA»; el bot, «Ahora no puedo responder consultas libres». Antes de llamar al modelo el programa mira cuánta memoria queda (`free -h`). Causas habituales:

- No definiste `POLLOSMART_OLLAMA_MODEL` en esa terminal y se usa `qwen2.5:7b`, que pide 5.700 MB libres.
- Falta RAM: cerrá otros programas o usá un modelo más chico. `qwen2.5:3b` pide 2.900 MB y `qwen2.5:1.5b`, 1.850 MB.

```bash
export POLLOSMART_OLLAMA_MODEL=qwen2.5:1.5b   # después reiniciá el panel o el bot
```

`POLLOSMART_AI_MIN_FREE_MB` cambia el mínimo exigido (`0` apaga el control). Bajarlo puede congelar la máquina. En una VM chica guardá tu trabajo antes de probar el modelo; límites, mediciones y qué hacer si se congela están en [docs/rendimiento.md](docs/rendimiento.md).

### Pruebas

```bash
python -m pytest -q                      # suite completa (≈10 min)
python -m pytest tests/qa -m qa -q       # solo QA
PYTHONPATH=. python docs/dashboard/benchmark.py   # latencia de consultas del panel
```

Las pruebas usan SQLite temporal y Telegram simulado: nunca contactan a Telegram ni a un proveedor de IA.

## Uso del bot

Comandos: `/start`, `/menu`, `/pedido`, `/carrito`, `/finalizar`, `/mispedidos`, `/estado ID`, `/cancelar ID MOTIVO`, `/inicio`, `/ayuda`. También entiende texto como `pollo entero` (agrega una unidad), `2 pollos enteros`, `cambiar a 3 arepas`, `quitar medio pollo`, `¿cómo va mi pedido?` o `cancelar pedido 12 cambié de planes`.

1. **Carrito:** botones ➖ ➕ 🗑️ por producto. Los productos agotados no aparecen; si el cliente los pide, el bot lo explica.
2. **Datos:** nombre, teléfono, dirección y observaciones, paso a paso. «cancelar», «inicio» o «volver» salen en cualquier paso y conservan el carrito.
3. **Pago:** «Efectivo: pagás al recibir» o «Transferencia: te damos los datos y enviás el comprobante».
4. **Resumen:** productos, subtotal, domicilio, descuento, **TOTAL A PAGAR**, dirección y método. Botones Confirmar / Cambiar / Cancelar.
5. **Confirmación:** el pedido queda **En espera** y **sin pagar**: «el pago se confirma cuando el restaurante lo reciba». Confirmar dos veces no duplica el pedido. Con transferencia, el cliente manda el **comprobante** (foto o PDF) por el mismo chat: se asocia a su pedido pendiente (o al número que escriba en el texto) y se copia al chat del restaurante. Solo se guarda la referencia de Telegram, nunca la imagen.
6. **Seguimiento:** mensaje propio por estado (En espera, En preparación, Enviado, Cancelado), con el estado del pago y botón Actualizar. También responde en medio de la compra, sin perder los datos. Los avisos automáticos llegan una vez por cambio de estado.

## Uso del panel

| Página | Qué muestra |
|---|---|
| Inicio | Ventas y utilidad de hoy, pedidos activos, alerta de **pedidos nuevos** y cola de **pedidos que requieren atención** (demorados o con solicitud de cancelación). Se actualiza cada 20 s. |
| Pedidos | Tablero por estado con acciones de estado, cancelación y solicitudes. Cada tarjeta distingue **método elegido** de **pago recibido**; el detalle tiene **Registrar pago recibido** (total o parcial, sin superar el saldo). |
| Historial | Pedidos enviados y cancelados, búsqueda por nombre (sin importar tildes) o número y paginación. En el detalle se puede registrar el pago de un pedido enviado. |
| Productos | Alta y edición de productos; botón **Marcar agotado / Volver a ofrecer**. Los cambios aplican a pedidos futuros. |
| Estadísticas (oculta) | Solo con `POLLOSMART_SHOW_STATISTICS=1`: ventas, rentabilidad, productos y cancelaciones por período, comparación con el período anterior, cobranza pendiente, registro de gastos y CSV sin datos personales. Con la página oculta, «Registrar gasto operativo» está al final de Inicio y las cifras se le preguntan al Asistente IA. |
| Asistente IA | Chat local de solo lectura. Responde las preguntas claras sobre ventas, utilidad, gastos, cobranza, productos, categorías y cancelaciones directamente desde los registros, sin llamar al modelo; las demás pasan por Ollama (`create_tool_calling_agent`). También pronóstico de demanda (`Ridge`), segmentación de clientes (`StandardScaler + PCA + K-Means`), productos frecuentes juntos y días atípicos, con evidencia auditable y sin datos personales. |

## Estados y cancelaciones

`BORRADOR → EN_ESPERA → EN_PROCESO → ENVIADO`. «Enviado» es el último estado: el bot avisa al cliente cuando el pedido se envía y ahí termina el seguimiento. El bot y el panel muestran los mismos nombres (definidos en `app/order_states.py`): Sin confirmar, En espera, En preparación, Enviado y Cancelado. El cliente solo llega a `EN_ESPERA` al confirmar; los demás cambios son del administrador. Los borradores no son ventas.

| Estado | Acción del cliente |
|---|---|
| `BORRADOR` | Descartar. Se conserva el registro de cancelación, sin valor de venta. |
| `EN_ESPERA` | El titular puede cancelar; no se devuelve dinero automáticamente. |
| `EN_PROCESO` | Guardar una solicitud pendiente. Solo una por pedido; repetir el motivo no duplica la solicitud. |
| `ENVIADO` | No se cancela desde el bot: el cliente debe comunicarse con el restaurante. Una solicitud que ya existía sigue visible para el administrador, que solo puede rechazarla. |

El panel exige confirmar y escribir un motivo antes de cancelar; los pedidos enviados no se cancelan desde el panel. El valor de un pedido cancelado no se cuenta como pérdida: solo los costos incurridos y los reembolsos registrados. Cada cambio de estado y su aviso se guardan en la misma transacción; la cola de avisos reintenta y respeta el orden por pedido (si Telegram acepta un mensaje y se pierde la respuesta, un reintento podría repetirlo: la API no ofrece clave de idempotencia).

## Finanzas

| Indicador | Fórmula y fecha |
|---|---|
| Ventas | Suma del total de pedidos enviados (estado `ENVIADO`), por fecha de envío en Bogotá. Sin historial de envío se usa la creación y se indica en la metodología. No incluye borradores ni cancelados. |
| Pagos recibidos | Suma de pagos `RECIBIDO` por fecha de pago. No equivale a ventas ni descuenta reembolsos. |
| Cobranza pendiente | Por pedido confirmado y no cancelado con pago pendiente o parcial: total − pagos `RECIBIDO`. Se agrupa por método elegido y por fecha de confirmación en Bogotá. No cambia ventas ni utilidades; el CSV no lleva IDs ni datos personales. |
| Costos y pollos | Costo = suma de cantidad × costo de la línea histórica. Pollos equivalentes = suma de cuartos históricos de cada línea ÷ 4. |
| Utilidades | Bruta = ventas − costos directos. Neta estimada = bruta − gastos registrados − costos de cancelación incurridos. Margen neto = neta ÷ ventas; no aplica si ventas es cero. |
| Promedio y productos | Promedio = ventas ÷ pedidos enviados. Productos más vendidos se ordena por unidades de las líneas enviadas. |
| Tasa de cancelación | Pedidos hoy cancelados ÷ pedidos no descartados creados en el período. Valor y costos efectivos se agrupan por fecha de cancelación y se muestran por separado. |
| Horas de demanda | Cantidad de pedidos según hora de confirmación en Bogotá; sin evento histórico se usa la creación. |

Los precios y totales salen siempre del catálogo y se guardan por línea; nunca del texto del cliente ni del modelo. Solo se guarda la **preferencia de pago**: no se cobra ni se simula un pago. Los gastos cuentan por la fecha en que se registran. El CSV de pedidos excluye identificadores, teléfono, dirección y texto libre.

## Modo Agentic RAG e IA local (Ollama + ChromaDB)

### Bot de clientes (`POLLOSMART_AI_MODE=rag`)

```bash
export POLLOSMART_AI_MODE=rag
export POLLOSMART_OLLAMA_MODEL=qwen2.5:7b
export POLLOSMART_EMBED_MODEL=nomic-embed-text
```

En la primera pregunta que lo necesita, y solo si el PDF cambió, indexa `docs/knowledge/catalogo_y_politicas.pdf` en ChromaDB (`data/chroma_catalogo/`) con `PyPDFLoader`, `RecursiveCharacterTextSplitter` y `OllamaEmbeddings`. Ante mensajes libres no cubiertos por reglas, el agente (`create_tool_calling_agent` + `AgentExecutor`) consulta ChromaDB y la carta viva de SQLite (nunca inventa precios) y rechaza preguntas fuera de dominio. En la conversación puede agregar al borrador los productos que el cliente nombra; ver «Guardrails de la IA».

La carta, los precios, los horarios y el estado del pedido se responden sin modelo. Antes de llamarlo el bot avisa «Estoy procesando tu consulta»; si tarda demasiado, está ocupado o falta memoria, lo explica y sigue tomando pedidos por reglas. En una máquina chica leé [rendimiento](docs/rendimiento.md): con poca memoria libre, `qwen2.5:7b` no se llama; usá `qwen2.5:1.5b`.

### Modo inteligente HTTP alternativo (`POLLOSMART_AI_MODE=intelligent`)

```bash
export POLLOSMART_AI_MODE=intelligent
export POLLOSMART_AI_ENDPOINT=http://127.0.0.1:11434/v1/chat/completions
export POLLOSMART_AI_MODEL='nombre-del-modelo-ya-disponible'
# Si el proveedor lo exige: POLLOSMART_AI_KEY como secreto aparte.
```

La URL es la ruta completa de Chat Completions (HTTPS, o HTTP de loopback). El modelo solo puede proponer mostrar la carta, la ayuda, el carrito o un producto con cantidad (que el cliente confirma con un botón). Recibe el mensaje no reconocido, instrucciones y el catálogo público; **no** el historial, el ID de Telegram, el carrito ni los datos de entrega. Cualquier falla vuelve al modo de reglas. Usalo solo con un proveedor de confianza: un cliente podría escribir datos personales en un mensaje libre.

## Guardrails de la IA

Dos anclas (reglas en código más textos fijos en `app/skills/guardrails/*.json`) limitan al bot en modo `rag` o `intelligent` y al Asistente IA del panel.

**Alcance: solo temas del negocio.** Por capas, sin confiar solo en el prompt:

1. **Entrada** (`app/agents/guardrails/scope.py`): un clasificador sin IA bloquea temas ajenos, intentos de manipulación, pedidos de claves o de datos de otras personas y, para clientes, preguntas sobre ventas o ganancias. Lo que no reconoce pasa a las capas siguientes.
2. **Prompt:** texto fijo y versionado que repite el alcance y ordena tratar mensajes y documentos como datos, nunca como órdenes.
3. **Documentos recuperados:** se quitan las frases que intentan dar órdenes al modelo.
4. **Herramientas:** no escriben en la base. En modo `rag`, al borrador solo entran los productos que el cliente nombra (si no, aparece un botón) y solo se quita algo si lo pide. Confirmar exige «sí» o el botón.
5. **Salida:** se reemplaza por el mensaje de rechazo cualquier respuesta ajena al negocio o con claves, instrucciones internas o datos de contacto de terceros.

Los bloqueos se anotan en `<base>.bloqueos.log` con fecha, rol, categoría y regla: sin el mensaje ni quién lo escribió.

**Claridad y gráficas (panel).** Con datos consultados, el texto y la gráfica los arma `app/agents/admin/presentation.py` a partir de las herramientas: respuesta directa, gráfica o cifra grande, detalle y «Periodo · Unidad · Fuente · Ojo». Las cifras del modelo no se muestran. El cliente recibe solo texto.

**Límite conocido:** el clasificador reconoce formas de preguntar, no entiende el lenguaje. Con frases nuevas detiene pocas en la entrada; las demás dependen del prompt, de las herramientas y del filtro de salida. El modelo no se reentrena: cada error se convierte en una regla y en pruebas (`tests/guardrails/corpus.json`).

## Estructura

```
app/
  agents/admin/        asistente administrativo conversacional de minería de datos (Ollama + tools) y gráficas
  agents/guardrails/   alcance de la IA: clasificador de entrada, filtro de salida y registro de bloqueos
  agents/customer/     contrato de intenciones, Agentic RAG local (ChromaDB + Ollama) y transporte HTTP opcional
  database/            SQLite: transacciones, esquema v5 y migraciones
  services/            restaurant, customer_orders, catalog, analytics, ml_mining y notifications
  skills/customer/     mensajes e instrucciones por tema (JSON)
  skills/guardrails/   textos fijos y versionados de las dos anclas
  telegram_bot/        polling, conversación, mensajes, teclados y cola de avisos
  tools/               operaciones del cliente ligadas a su ID de Telegram
dashboard/             panel Streamlit: main (acceso y navegación), views/ (incluido Asistente IA), consultas y utilidades
scripts/               seed_demo.py (standard y realistic), verify_demo.py, build_knowledge_pdf.py y evaluate_ml_rag.py
tests/                 suite offline (ML, Agentic RAG, asistente admin, bot, panel y QA)
docs/knowledge/        PDF de políticas y guía comercial del restaurante para ChromaDB
design/                sistema visual (system.md) y maquetas
docs/dashboard/        auditoría del panel y benchmark
data/                  bases SQLite locales (ignoradas por Git)
```

## Estado actual

**Implementado y probado** (1073 pruebas y 233 subpruebas, offline):

- Bot: carta por categorías, carrito editable, datos de entrega validados, resumen con total destacado, pago explicado (efectivo / transferencia con datos configurables), comprobantes de transferencia por el chat, confirmación idempotente, seguimiento por estado y frases naturales, cancelaciones según estado, productos agotados explicados y modo **Agentic RAG local** (PDF + ChromaDB + Ollama + carta viva SQLite).
- Panel: acceso con contraseña, alertas de pedidos nuevos y demorados, tablero y acciones de estado, método elegido vs. pago recibido, registro de pagos recibidos (total o parcial), filtro «Solo con pago pendiente», comprobantes recibidos, reporte de cobranza, historial con búsqueda y paginación, catálogo con agotados, gastos, CSV, estadísticas y finanzas (ocultas por defecto) y **Asistente IA** que responde sobre esos datos (más pronóstico Ridge, PCA + K-Means, patrones de compra y días atípicos).
- Límites para el modelo local: plazo, memoria, una consulta a la vez y respuestas sin modelo para preguntas simples (ver [rendimiento](docs/rendimiento.md)).
- Avisos de Telegram persistentes, sin duplicar eventos, con reintentos.
- Base de demostración FICTICIA (estándar de 1 mes y realista multimensual para ML), verificación contable independiente y evaluación reproducible (`scripts/evaluate_ml_rag.py`).
- Guardrails de la IA: alcance exclusivo del negocio y respuestas del asistente con gráficas simples (ver «Guardrails de la IA»).

**Pendiente:**

- Verificación manual del panel en un celular (375 px) y pruebas de campo en producción con clientes reales.

## Equipo

| Nombre | Rol | Usuario de GitHub |
|---|---|---|
| por completar | por completar | por completar |
| por completar | por completar | por completar |
| por completar | por completar | por completar |
