# PolloSmart AI

Sistema de pedidos para un restaurante de pollos: un **bot de Telegram** en español donde los clientes arman su pedido, y un **panel web local** (Streamlit) donde el restaurante lo atiende, administra la carta y consulta sus finanzas. Los dos comparten una única base **SQLite**.

El bot funciona por reglas, sin proveedor de IA. Hay un modo inteligente opcional que solo interpreta mensajes libres; nunca confirma, cancela ni cambia precios.

> 📷 **Captura pendiente:** conversación del bot (carta → resumen → confirmación).
> 📷 **Captura pendiente:** panel, página Inicio con alertas de pedidos.
> 📷 **Captura pendiente:** panel, Estadísticas del mes.

## Componentes

| Componente | Qué hace | Dónde |
|---|---|---|
| Bot de Telegram | Carta por categorías, carrito, datos de entrega, resumen con total, elección de pago, confirmación, seguimiento y cancelaciones. | `app/telegram_bot/`, `app/tools/`, `app/services/customer_orders.py` |
| Panel web | Inicio con alertas, tablero de pedidos, historial, productos (con agotados), estadísticas, finanzas, gastos y CSV. Acceso con contraseña. | `dashboard/` |
| SQLite | Catálogo, clientes, pedidos, historial de estados, pagos, cancelaciones, gastos y cola de avisos de Telegram. Esquema versionado (v5). | `app/database/` |
| Servicios | Reglas de negocio compartidas: pedidos, catálogo, finanzas y avisos. | `app/services/` |

## Instalación

Requisitos: Linux (probado en Ubuntu) y Python 3.12.

```bash
python3 -m venv .venv            # solo la primera vez
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Dependencias: `python-telegram-bot`, `httpx`, `streamlit`, `pandas`, `plotly` y `pytest` (versiones fijas en `requirements.txt`).

## Variables de entorno

No se cargan archivos `.env`: exportá las variables en cada terminal. Nunca pongas valores reales en el código, en Git ni en reportes.

| Variable | Uso | Por defecto |
|---|---|---|
| `POLLOSMART_DB` | Ruta de la base SQLite (usá una ruta absoluta y la misma en bot y panel). | `data/pollosmart.sqlite3` |
| `POLLOSMART_ADMIN_PASSWORD_HASH` | Hash de la contraseña del panel (se genera con `python -m dashboard.auth`). | obligatoria para el panel |
| `TELEGRAM_BOT_TOKEN` | Token del bot. Solo en la terminal del bot. | obligatoria para el bot |
| `POLLOSMART_DELIVERY_FEE` | Domicilio en COP enteros. | `5000` |
| `POLLOSMART_TRANSFER_INFO` | Datos para transferir que el bot muestra tras un pedido por transferencia (texto, hasta 300 caracteres). Sin ella usa un texto genérico y lo avisa en el registro. | sin definir |
| `POLLOSMART_RECEIPTS_CHAT_ID` | Chat de Telegram del restaurante (un grupo o tu chat con el bot) donde el bot copia los comprobantes de transferencia. Sin ella, el panel igual muestra que llegó un comprobante. | sin definir |
| `POLLOSMART_AI_MODE` | `deterministic` (reglas) o `intelligent`. | `deterministic` |
| `POLLOSMART_AI_ENDPOINT`, `POLLOSMART_AI_MODEL`, `POLLOSMART_AI_KEY` | Solo en modo inteligente. | sin definir |

## Cómo correr

### Preparar la base

```bash
source .venv/bin/activate
export POLLOSMART_DB="$PWD/data/pollosmart-telegram-test.sqlite3"
python -m app.database.sqlite        # crea o actualiza a v5; también acepta --db RUTA
```

Si la base es v1, v2 o v3, la actualización guarda antes una copia privada `*.bak`. Protegela: contiene los mismos datos personales. Detené bot y panel antes de actualizar.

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
python -m scripts.verify_demo --db data/pollosmart-demo.sqlite3
export POLLOSMART_DB="$PWD/data/pollosmart-demo.sqlite3"
streamlit run dashboard/main.py --server.address 127.0.0.1
```

`seed_demo.py` crea pedidos con los mismos servicios que el bot y el panel, con más pedidos de viernes a domingo y en horas pico, todos los estados, cancelaciones, pagos recibidos y pendientes, gastos y un producto agotado. Todo dato de persona dice FICTICIO. Se niega a escribir en `data/pollosmart.sqlite3` o en una base con datos no ficticios, y deja los avisos de Telegram marcados como enviados. **No inicies el bot con esta base.** `verify_demo.py` recalcula ventas, utilidad y margen por separado y los compara con el panel.

### Pruebas

```bash
python -m pytest -q                      # suite completa (≈4 min)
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
| Estadísticas | Ventas, rentabilidad, productos y cancelaciones por período, comparación con el período anterior, registro de gastos y CSV sin datos personales. |
| Asistente IA | Vista de lo que se podrá preguntar; todavía no está conectado. |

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

## Modo inteligente (opcional)

```bash
export POLLOSMART_AI_MODE=intelligent
export POLLOSMART_AI_ENDPOINT=http://127.0.0.1:11434/v1/chat/completions
export POLLOSMART_AI_MODEL='nombre-del-modelo-ya-disponible'
# Si el proveedor lo exige: POLLOSMART_AI_KEY como secreto aparte.
```

La URL es la ruta completa de Chat Completions (HTTPS, o HTTP de loopback). El modelo solo puede proponer mostrar la carta, la ayuda, el carrito o un producto con cantidad (que el cliente confirma con un botón). Recibe el mensaje no reconocido, instrucciones y el catálogo público; **no** el historial, el ID de Telegram, el carrito ni los datos de entrega. Cualquier falla vuelve al modo de reglas. Usalo solo con un proveedor de confianza: un cliente podría escribir datos personales en un mensaje libre.

## Estructura

```
app/
  agents/customer/     contrato de intenciones y transporte opcional de IA
  database/            SQLite: transacciones, esquema v3 y migraciones
  services/            restaurant, customer_orders, catalog, analytics, notifications
  skills/customer/     mensajes e instrucciones por tema (JSON)
  telegram_bot/        polling, conversación, mensajes, teclados y cola de avisos
  tools/               operaciones del cliente ligadas a su ID de Telegram
dashboard/             panel Streamlit: main (acceso y navegación), views/, consultas y utilidades
scripts/               seed_demo.py (base FICTICIA) y verify_demo.py (verificación del panel)
tests/                 suite offline; tests/qa/ con las pruebas de QA
design/                sistema visual (system.md) y maquetas
docs/dashboard/        auditoría del panel y benchmark
data/                  bases SQLite locales (ignoradas por Git)
```

## Estado actual

**Implementado y probado** (654 pruebas y 143 subpruebas, offline):

- Bot: carta por categorías, carrito editable, datos de entrega validados, resumen con total destacado, pago explicado (efectivo / transferencia con datos configurables), comprobantes de transferencia por el chat, confirmación idempotente, seguimiento por estado y frases naturales, cancelaciones según estado, productos agotados explicados.
- Panel: acceso con contraseña, alertas de pedidos nuevos y demorados, tablero y acciones de estado, método elegido vs. pago recibido, registro de pagos recibidos (total o parcial), filtro «Solo con pago pendiente», comprobantes recibidos, reporte de cobranza, historial con búsqueda y paginación, catálogo con agotados, estadísticas, finanzas, gastos y CSV.
- Avisos de Telegram persistentes, sin duplicar eventos, con reintentos.
- Base de demostración FICTICIA de un mes y verificación independiente de las cifras.

**Pendiente:**

- Agente administrativo (vista Asistente IA) y evaluación con un modelo real.
- Verificación manual con el bot real en Telegram y del panel en un celular (375 px).
