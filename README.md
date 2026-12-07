# PolloSmart AI — administración web y pedidos por Telegram

El bot atiende en español, usa la carta de SQLite y registra pedidos únicamente después de mostrar el resumen y recibir una confirmación. El modo predeterminado funciona con reglas, sin proveedor de IA.

## Iniciar el panel y Telegram juntos

En **las dos terminales**, desde la raíz del repositorio:

```bash
source .venv/bin/activate
export POLLOSMART_DB="$PWD/data/pollosmart-telegram-test.sqlite3"
```

Para la primera actualización, detené el bot y el panel. Ejecutá `python -m app.database.sqlite`: actualiza SQLite a v3 y guarda una copia privada `data/pollosmart-telegram-test.sqlite3.*.bak` antes de modificar una base v1/v2. Protegé la copia: contiene los mismos datos personales que la base. No uses `data/pollosmart.sqlite3` para estas pruebas.

**Terminal del panel:** generá el hash de la contraseña administrativa (mínimo 14 caracteres). Copiá solo el hash que produce el comando:

```bash
python -m dashboard.auth
read -rsp 'Hash administrativo: ' POLLOSMART_ADMIN_PASSWORD_HASH; printf '\n'
export POLLOSMART_ADMIN_PASSWORD_HASH
streamlit run dashboard/main.py --server.address 127.0.0.1
```

Abrí [http://localhost:8501](http://localhost:8501) desde Firefox **dentro de Ubuntu**. Ingresá la contraseña, no el hash. El panel no abre la base antes de autenticar, caduca la sesión a la hora y no debe exponerse por túnel ni proxy: la autenticación está pensada para un único administrador local.

**Terminal de Telegram:** usá la misma `POLLOSMART_DB` absoluta. Configurá el token por el ingreso oculto que se indica abajo y ejecutá `python -m app.telegram_bot.main`. No configures el token en el proceso de Streamlit. Cuando el bot está detenido, los eventos quedan en SQLite y se envían tras reiniciar el bot.

**Validación manual:** confirmá un pedido de prueba en Telegram sin pagarlo. Buscalo en **Pedidos → En espera**. Con una versión de Streamlit que admite `st.fragment` y la actualización automática habilitada en **Cuenta y configuración**, el listado se actualiza cada 20 segundos sin interrumpir los formularios abiertos. Si está deshabilitada o no está disponible, pulsá **Actualizar listado**.

Abrí el pedido con **Iniciar preparación**, marcá **Confirmo el cambio de estado** y pulsá **Iniciar preparación** para guardarlo. El pedido debe aparecer en **En proceso** y el cliente debe recibir el aviso. Probá una solicitud en **Pedidos → Solicitudes pendientes** y verificá que aprobarla o rechazarla no mueve dinero. Los pedidos enviados no se pueden cancelar desde el panel; sus solicitudes se pueden rechazar.

## Ejecutar y probar

Desde la raíz del proyecto en Ubuntu, con Python 3.12:

```bash
# Solo si no existe el entorno: python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

Antes de iniciar sobre una base de etapa 1, detené otros procesos del proyecto y guardá una **copia de seguridad protegida** de SQLite. Si hay WAL o procesos activos, usá la función de copia de seguridad de SQLite en lugar de copiar solo el archivo principal. Probá primero con una base separada:

```bash
export POLLOSMART_DB=data/pollosmart-telegram-test.sqlite3
export POLLOSMART_DELIVERY_FEE=5000
export POLLOSMART_AI_MODE=deterministic
python -m app.database.sqlite
# Opcional: datos para transferir (texto, hasta 300 caracteres). Sin ella el bot usa un texto genérico.
export POLLOSMART_TRANSFER_INFO="Banco · tipo y número de cuenta · titular"
# En Bash: pegá el token al recibir el aviso; no se muestra ni queda en el comando.
read -rsp 'Token de Telegram: ' TELEGRAM_BOT_TOKEN; printf '\n'
export TELEGRAM_BOT_TOKEN
python3 -m app.telegram_bot.main
# Cuando detengas el bot con Ctrl+C:
unset TELEGRAM_BOT_TOKEN
```

`POLLOSMART_DB` es opcional: sin esa variable se usa `data/pollosmart.sqlite3`. `app.database.sqlite` también acepta `--db RUTA`. No se cargan archivos dotenv automáticamente. No pegues el token en el código, en Git ni en reportes de errores. No ejecutes `prueba_telegram.py` en paralelo con el mismo bot: usá solo un proceso de polling por token.

### Prueba manual con @PolloSmart_Guti_bot

1. Abrí un chat **privado** con el bot y enviá `/start`. Deben aparecer el saludo con tu nombre de Telegram y el teclado con seis opciones.
2. Usá `/menu` o **Ver carta** y elegí una categoría (Pollos, Combos, Acompañamientos, Bebidas). Agregá con un botón o escribí `2 pollos enteros`. Usá **↩️ Categorías** para volver.
3. En **🛒 Mi carrito**, probá ➖, ➕ y 🗑️ en cada producto; también podés escribir `cambiar a 3 pollos enteros` o `quitar pollo entero`. Al tocar un botón, el bot reemplaza el mismo mensaje en lugar de enviar otro.
4. Pulsá **✅ Finalizar pedido** y completá los datos ficticios paso a paso. En cada paso podés tocar **❌ Cancelar compra** o escribir `cancelar`: el carrito se conserva. Si escribís `ayuda` o `carta`, el bot lo atiende como pedido y no lo guarda como dato.
5. Elegí efectivo o transferencia, revisá el resumen y confirmá. El resumen se reemplaza por la confirmación con el número de pedido y el estado **⏳ En espera**, **no pagado**. Si Telegram no pudo editar el mensaje y pulsás el botón otra vez, debe devolver el mismo número.
6. Reiniciá el proceso y probá `/mispedidos` y `/estado ID`. Desde otra cuenta, ese ID no debe poder consultarse ni cancelarse.
7. Probá `/cancelar ID MOTIVO` sobre tu pedido en espera. Para descartar un borrador, usá `/cancelar` y **Descartar borrador**.

Comandos: `/start`, `/menu`, `/pedido`, `/carrito`, `/mispedidos`, `/estado ID`, `/cancelar ID MOTIVO`, `/ayuda`. También podés escribir `finalizar`, `estado 12` o `cancelar pedido 12 Cambié de planes`. Los botones **🏠 Inicio** y **↩️ Categorías** permiten volver desde la carta, el carrito y la ayuda. Los estados se muestran con nombres legibles: Sin confirmar, En espera, En preparación, En camino, Entregado y Cancelado. Aparecen aclaraciones cuando un nombre coincide con varios productos. El carrito se guarda en SQLite; si el bot se reinicia antes de confirmar, volvé a abrir el carrito y completá el formulario otra vez.

## Arquitectura y controles

| Capa | Responsabilidad |
|---|---|
| `app/telegram_bot/` | Polling, chat privado, teclados, conversación y resumen. El ID se toma del usuario de Telegram y nunca de texto ni de un botón. |
| `app/tools/customer_tools.py` | Operaciones validadas y ligadas a ese ID: `products`, `create_draft`, `add_product`, `remove_product`, `change_quantity`, `cart`, `calculate_total`, `confirm_order`, `orders`, `status`, `request_cancellation` y `discard_draft`. |
| `app/services/restaurant.py`, `app/services/customer_orders.py` | Reglas de negocio y propiedad en transacciones SQLite. Se reutilizan catálogo, persistencia de líneas, confirmación y cancelaciones. `Restaurant` es una interfaz interna de confianza, no autentica administradores y no se expone al bot. |
| `app/skills/customer/` | Siete Skills: atención, carta, pedidos, datos, domicilio, cancelaciones y seguridad. Cada JSON aporta un mensaje usado en modo determinista y una instrucción incluida en el contexto del modo inteligente. Se cargan al crear la conversación. |
| `app/agents/customer/` | Contrato `IntentProvider`, validación de intenciones y transporte opcional compatible con Chat Completions. El modelo no recibe código, SQL, Tools ejecutables ni credenciales de Telegram. |

Los productos y los importes salen del catálogo y del servicio, no del lenguaje del usuario ni del modelo. Los precios se guardan por línea; la edición explícita de cantidad usa el precio disponible en ese momento. El domicilio se define en COP enteros al abrir el borrador (5000 por defecto). Se conservan los descuentos registrados; el bot no ofrece promociones ni permite fijar un descuento. Solo se guarda la **preferencia de pago**: no se cobra ni se simula un pago recibido. La confirmación verifica titularidad, disponibilidad y que el carrito coincida con el resumen. La clave de confirmación queda registrada de forma atómica y no dispara una segunda compra.

### Modo inteligente opcional

El modo de reglas cubre todas las operaciones de pedido. Para añadir interpretación de mensajes que las reglas no reconocen, configurá expresamente:

```bash
export POLLOSMART_AI_MODE=intelligent
export POLLOSMART_AI_ENDPOINT=http://127.0.0.1:11434/v1/chat/completions
export POLLOSMART_AI_MODEL='nombre-del-modelo-ya-disponible'
# Si el proveedor lo exige: definí POLLOSMART_AI_KEY como secreto independiente.
```

La URL debe ser la ruta completa de Chat Completions, HTTPS o HTTP de loopback. El servidor y el modelo tienen que existir: el bot no instala ni descarga nada. La salida válida se limita a mostrar carta, ayuda o carrito, o proponer un producto y una cantidad con un botón; esa propuesta no modifica el carrito hasta que el cliente pulsa el botón. La IA no puede confirmar, cancelar, cambiar precios ni ejecutar funciones administrativas. Las respuestas inválidas, fallas o demoras del proveedor vuelven al comportamiento de reglas.

El proveedor recibe el mensaje libre no reconocido, instrucciones y nombres/IDs públicos del catálogo, **no** el historial, ID de Telegram, carrito ni los campos recopilados durante el formulario. Un cliente igual podría pegar datos personales en un mensaje libre: habilitá este modo solo con un proveedor de confianza y avisá a los clientes. El bot incluye un aviso al iniciar en modo inteligente. No reutiliza credenciales de otros programas.

## Estados, cancelaciones y migración

`BORRADOR → EN_ESPERA → EN_PROCESO → ENVIADO → COMPLETADO`. El cliente completa la primera transición; las otras se reservan a operaciones administrativas de confianza, desde el tablero administrativo. Los borradores no están en la consulta de pedidos vigentes del restaurante ni en el historial confirmado del cliente; un borrador descartado tampoco se trata como una venta.

| Estado | Acción del cliente |
|---|---|
| `BORRADOR` | Descartar. Se conserva el registro de cancelación, sin valor de venta. |
| `EN_ESPERA` | El titular puede cancelar; no se devuelve dinero automáticamente. |
| `EN_PROCESO` | Guardar una solicitud pendiente. Solo una por pedido; repetir el motivo no duplica la solicitud. |
| `ENVIADO` | Guardar una solicitud para gestión especial, sin cambiar el estado. |
| `COMPLETADO` | No se cancela directamente. |

`cancellation_requests` conserva titular, motivo y resolución. El panel exige confirmar y escribir un motivo antes de cancelar. `cancellations` y `order_history` conservan el resultado y el responsable. El valor de un pedido cancelado no se contabiliza como pérdida; solo se registran costos incurridos y reembolsos que ya ocurrieron.

SQLite v3 conserva IDs y referencias, agrega resolución de solicitudes y una cola persistente de Telegram. La actualización comprueba claves foráneas antes de confirmar. La migración de v1 distingue la confirmación explícita del pago; en v2 solo restaura pedidos con evidencia inequívoca de confirmación que fueron reclasificados por la migración. Los casos ambiguos no se promueven automáticamente. La carta existente no se sobrescribe.

El cambio de estado y su evento se confirman en la misma transacción. El bot de Telegram procesa la cola con reintentos persistentes y mantiene el orden de eventos por pedido. Los eventos tienen claves únicas. Si Telegram acepta un mensaje pero se pierde la respuesta o no se confirma localmente, un reintento puede entregar el mensaje dos veces: la API no ofrece una clave de idempotencia de envío.

## Finanzas e historial

| Indicador | Fórmula y fecha |
|---|---|
| Ventas | Suma del total de pedidos completados, por fecha de finalización en Bogotá. Sin historial de finalización se usa la creación y se indica en la metodología. No incluye borradores ni cancelados. |
| Pagos recibidos | Suma de pagos `RECIBIDO` por fecha de pago. No equivale a ventas ni descuenta reembolsos. |
| Costos y pollos | Costo = suma de cantidad × costo de la línea histórica. Pollos equivalentes = suma de cuartos históricos de cada línea ÷ 4. |
| Utilidades | Bruta = ventas − costos directos. Neta estimada = bruta − gastos registrados − costos de cancelación incurridos. Margen neto = neta ÷ ventas; no aplica si ventas es cero. |
| Promedio y productos | Promedio = ventas ÷ pedidos completados. Productos más vendidos se ordena por unidades de las líneas completadas. |
| Tasa de cancelación | Pedidos hoy cancelados ÷ pedidos no descartados creados en el período. Valor y costos efectivos se agrupan por fecha de cancelación y se muestran por separado. |
| Horas de demanda | Cantidad de pedidos según hora de confirmación en Bogotá; sin evento histórico se usa la creación. |

Los reembolsos de pedidos cancelados no reducen de nuevo las ventas completadas. Los costos o gastos no registrados pueden subestimar desembolsos; la utilidad es estimada y no se calcula si hay líneas históricas inconsistentes. El CSV de pedidos se filtra por fecha y estado; excluye identificadores del pedido y del cliente, teléfono, dirección y campos de texto libre. La búsqueda por nombre se limita a la pantalla privada.

`dashboard/main.py` controla autenticación y navegación; `dashboard/views/` presenta los casos de uso. `app/services/catalog.py` y `analytics.py` operan sobre el mismo SQLite del bot. La vista Asistente IA es un punto de conexión futuro: no ejecuta un agente ni produce respuestas ficticias.

## Verificación y límites

Las pruebas usan SQLite temporal y objetos simulados: cubren migración, reversión ante referencias inválidas, carrito, resumen, aislamiento, reintentos de confirmación concurrentes, pedidos persistentes, cancelaciones, alcance y modo sin IA. Las pruebas anteriores que asumían `EN_ESPERA → EN_PROCESO` al confirmar ahora verifican que quede en `EN_ESPERA` hasta la aceptación administrativa. No se ejecuta `prueba_telegram.py` ni se contacta a Telegram o al proveedor en la suite.

El entorno de trabajo bloqueó la creación de `.env.example`; los ejemplos de variables anteriores son la alternativa segura. Las reglas de `.gitignore` excluyen dotenv, la base, el entorno virtual, archivos de claves y `prueba_telegram.py`. Verificá el contenido del índice antes de añadir archivos: ignorar un nombre no desversiona algo ya rastreado.

Pendientes fuera del alcance: prueba real vía Telegram, evaluación con un modelo real, agente administrativo definitivo y simulación anual.
