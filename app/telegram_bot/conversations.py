"""Transport-independent conversation and explicit confirmation protocol."""
import asyncio
import re
import unicodedata
from uuid import uuid4

from app.agents.customer.provider import load_skills, validate_intent
from app.agents.guardrails import log_block, output, rejection
from app.agents.guardrails.scope import classify, injection_reason
from app.agents.runtime import SLOW, AIUnavailable, is_timeout
from app.services.customer_orders import checkout_details
from app.telegram_bot.messages import (HELP, PROMPTS, Reply, cart_text, confirmation_text, cop, greeting,
                                       order_text, status_detail, summary_text)
from app.tools.customer_tools import CustomerTools

FIELDS = ('name', 'phone', 'address', 'notes', 'payment')
PAGE, EDITABLE = 8, 12  # Products per page; cart lines with edit buttons.
MENU, CART, HOME = ('🍗 Ver carta', 'menu:0'), ('🛒 Mi carrito', 'cart:0'), ('🏠 Inicio', 'home:0')
STOP = ('❌ Cancelar compra', 'stop:0')
STOP_WORDS = ('cancelar', 'cancelar compra', 'salir', 'volver', 'inicio')
ACTIVE = ('EN_ESPERA', 'EN_PROCESO')
# «¿Cómo va mi pedido?», «dónde está el pedido 12», «seguimiento»: punctuation and accents already removed.
TRACK = re.compile(r'(?:(?:(?:como va|como anda|donde esta|que pasa con|que paso con|cuando llega|ya viene|'
                   r'seguimiento de|seguir|rastrear|estado de)\s+)?(?:mi|el)\s+pedido(?:\s+([0-9]{1,19}))?'
                   r'|estado|seguimiento|cuando llega|ya viene|como va)')
DEFAULTS = ('Nombre', '1234567', 'Calle 1', '', 'efectivo')
# Simple, exact questions answered from the catalog or the document, without calling the model.
MENU_QUESTION = re.compile(r'(?:(?:ver|mostrar|mostrame|muestrame|pasame|quiero ver) )?(?:la )?(?:carta|menu)'
                           r'(?: por favor| porfa)?|que (?:venden|tienen|ofrecen)')
PRICE_QUESTION = re.compile(r'(?:cuanto (?:vale|valen|cuesta|cuestan|sale|salen)|que (?:precio|valor) tienen?|'
                            r'(?:precio|valor) (?:de|del)) (?:(?:el|la|los|las|un|una) )?(.+?)(?: por favor| porfa)?')
HOURS_QUESTION = re.compile(r'(?:(?:que|cuales son (?:los |sus )?) ?)?horarios?(?: de atencion)?'
                            r'(?: tienen| manejan)?|(?:a|hasta) que hora (?:abren|cierran|atienden)'
                            r'(?: (?:hoy|los (?:sabados|domingos|festivos)|entre semana))?')
# What the customer reads when the model cannot answer; never details of the machine.
UNAVAILABLE = {
    'timeout': SLOW,
    'busy': 'Estoy procesando otra consulta. Esperá un momento y probá de nuevo.',
    'memory': 'Ahora no puedo responder consultas libres. Mirá la carta con /menu o escribí, por ejemplo, '
              '«2 pollos enteros».',
}
AFFIRMATIVE = frozenset({'si', 'confirmo', 'confirmar', 'dale', 'listo', 'de una', 'ok', 'claro',
                         'si confirmo', 'si dale', 'si por favor', 'acepto', 'confirmar pedido'})
NEGATIVE = frozenset({'no', 'no confirmo', 'cancelar', 'descartar'})
SLOT_LABELS = (('name', 'nombre'), ('phone', 'teléfono'), ('address', 'dirección'),
               ('payment', 'método de pago (efectivo o transferencia)'))
BUTTONS = {'Ver carta': '/menu', 'Realizar pedido': '/pedido', 'Ver carrito': '/carrito',
           'Consultar mis pedidos': '/mispedidos', 'Cancelar pedido': '/cancelar', 'Ayuda': '/ayuda'}
ALIASES = {'hola': '/start', 'buenas': '/start', 'carta': '/menu', 'menu': '/menu',
           'quiero hacer un pedido': '/pedido', 'carrito': '/carrito', 'mis pedidos': '/mispedidos',
           'ayuda': '/ayuda', 'cancelar pedido': '/cancelar', 'cancelar': '/cancelar',
           'inicio': '/inicio', 'volver': '/inicio', 'finalizar': '/finalizar'}


def unavailable_text(error):
    """Friendly text for a slow or unavailable model; None for any other failure."""
    if isinstance(error, AIUnavailable):
        return UNAVAILABLE.get(error.reason, SLOW)
    return SLOW if is_timeout(error) else None


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFD', value.casefold()) if not unicodedata.combining(c))


def singular(word):
    # Spanish plurals: «personales» → «personal», «pollos» → «pollo».
    if len(word) > 4 and word.endswith('es') and word[-3] in 'lrndz':
        return word[:-2]
    return word.removesuffix('s')


def words(value):
    return [singular(word) for word in re.findall(r'[a-z0-9]+', normalized(value))
            if word not in ('de', 'del', 'el', 'la')]


def category_groups(products):
    # «Pollos», «pollos» and « Pollos » typed in the dashboard are one category for customers.
    groups = {}
    for product in products:
        groups.setdefault(' '.join(normalized(product['category']).split()), []).append(product)
    return list(groups.values())


def product_matches(query, products):
    wanted = words(query)
    return [p for p in products if words(p['name']) == wanted] or [
        p for p in products if wanted and all(word in words(p['name']) for word in wanted)]


class CustomerConversation:
    def __init__(self, orders, provider=None, transfer_info=None):
        self.orders = orders
        self.provider = provider
        # Bank details come only from configuration; never invented or stored in code.
        self.transfer_info = ' '.join(transfer_info.split())[:300] or None if isinstance(transfer_info, str) else None
        self.skills = load_skills()

    def skill(self, name):
        return self.skills[name]['message']

    def home(self):
        return Reply('🏠 ¿Qué querés hacer?', (MENU, CART, ('📦 Mis pedidos', 'mine:0'), ('ℹ️ Ayuda', 'help:0')),
                     (2, 2))

    def categories(self, tools):
        names = [group[0]['category'] for group in category_groups(tools.products())]
        if not names:
            return Reply('Por ahora no hay productos disponibles. Probá más tarde.', (HOME,))
        buttons = tuple((name[:40], f'cat:{index}:0') for index, name in enumerate(names))
        layout = (2,) * (len(buttons) // 2) + (1,) * (len(buttons) % 2) + (2,)
        return Reply(f"{self.skill('carta')}\nElegí una categoría:", buttons + (CART, HOME), layout)

    def menu(self, tools, category=0, page=0):
        products = tools.products()
        groups = category_groups(products)
        if not 0 <= category < len(groups):
            return self.categories(tools)  # The catalog changed since the button was sent.
        items, name = groups[category], groups[category][0]['category']
        visible = items[page * PAGE:page * PAGE + PAGE]
        if not visible:
            return self.categories(tools)
        buttons = [(f"Agregar {p['name'][:40]}", f"add:{p['id']}:1") for p in visible]
        pages = []
        if page:
            pages.append(('⬅️ Anterior', f'cat:{category}:{page - 1}'))
        if (page + 1) * PAGE < len(items):
            pages.append(('Siguiente ➡️', f'cat:{category}:{page + 1}'))
        layout = (1,) * len(buttons) + ((len(pages),) if pages else ()) + (2,)
        return Reply(f"{self.skill('carta')} · {name[:40]}\n" + '\n'.join(
            f"• {p['name'][:80]}: {cop(p['price'])} — {p['description'][:100]}" for p in visible),
            tuple(buttons + pages) + (('↩️ Categorías', 'menu:0'), CART), layout)

    def cart(self, tools, cart=None):
        cart = cart if cart is not None else tools.cart()
        if not cart or not cart['items']:
            return Reply('🛒 Tu carrito está vacío. Usá /menu para ver qué podés agregar.', (MENU, HOME), (2,))
        editable = cart['items'][:EDITABLE]
        buttons = tuple(button for i in editable for button in (
            (f"➖ {i['name'][:24]}", f"dec:{i['product_id']}"), ('➕', f"inc:{i['product_id']}"),
            ('🗑️', f"del:{i['product_id']}")))
        sold_out = sold_out_names(tools, cart)
        if sold_out:  # Checkout would be refused anyway; say why before asking for delivery data.
            return Reply(f"{cart_text(cart)}\n\n😔 Se agotó: {', '.join(sold_out)}. Quitalo con 🗑️ para poder "
                         'finalizar el pedido.', buttons + (('🍗 Seguir pidiendo', 'menu:0'), HOME),
                         (3,) * len(editable) + (2,))
        return Reply(cart_text(cart), buttons + (
            ('✅ Finalizar pedido', f"checkout:{cart['id']}"), ('🍗 Seguir pidiendo', 'menu:0'), HOME),
            (3,) * len(editable) + (1, 2))

    def step(self, tools, session, action, product_id):
        cart = tools.cart()
        item = next((i for i in cart['items'] if i['product_id'] == product_id), None) if cart else None
        if item is None:
            return self.cart(tools, cart)
        quantity = item['quantity'] + (1 if action == 'inc' else -1)
        if action == 'del' or quantity < 1:
            return self.edit(tools, session, 'remove', product_id)
        return self.edit(tools, session, 'set', product_id, quantity)

    def prompt(self, field, back=False):
        message = {'name': self.skill('datos'), 'address': self.skill('domicilio'), **PROMPTS}[field]
        if field == 'payment':
            return Reply(message, (('💵 Pagar en efectivo', 'payment:efectivo'),
                                   ('🏦 Pagar por transferencia', 'payment:transferencia'),
                                   ('↩️ Volver al resumen', 'review:0') if back else STOP))
        return Reply(message, (STOP,))

    def review(self, session):
        checkout = session['checkout']
        checkout.pop('repay', None)
        cart = checkout['cart']
        return Reply(summary_text(cart, *checkout['fields']),
                     (('✅ Confirmar pedido', f"confirm:{cart['id']}:{checkout['key']}"),
                      ('✏️ Cambiar', 'change:0'), ('❌ Cancelar', 'stop:0')), (1, 2))

    def checkout(self, tools, session, order_id=None):
        cart = tools.cart()
        if not cart or not cart['items'] or order_id not in (None, cart['id']):
            return Reply('No hay un carrito vigente con productos para confirmar.')
        if sold_out_names(tools, cart):
            return self.cart(tools, cart)
        session['checkout'] = {'cart': cart, 'fields': [], 'key': uuid4().hex}
        return self.prompt('name')

    def collect(self, session, value):
        checkout = session['checkout']
        fields = checkout['fields']
        index = len(fields)
        if index == len(FIELDS):
            if checkout.get('repay'):  # Changing only the payment method from the summary.
                fields[4] = checkout_details(*DEFAULTS[:4], normalized(value))[4]
                return self.review(session)
            return Reply('Revisá el resumen y usá el botón «Confirmar pedido», o /carrito para modificarlo.')
        if index == 3 and normalized(value) in ('sin observaciones', 'ninguna', 'no'):
            value = ''
        if index == 4:
            value = normalized(value)
        pending = (*fields, value, *DEFAULTS[index + 1:])
        validated = checkout_details(*pending)
        fields.append(validated[index])
        if len(fields) < len(FIELDS):
            return self.prompt(FIELDS[len(fields)])
        return self.review(session)

    def edit(self, tools, session, mode, product_id, quantity=0):
        if not 1 <= quantity <= 99 and mode != 'remove':
            return Reply('Ingresá una cantidad entre 1 y 99.')
        cart = tools.create_draft() if mode == 'add' else tools.cart()
        if not cart:
            return Reply('No hay un carrito para editar.')
        if mode == 'add':
            cart = tools.add_product(cart['id'], product_id, quantity)
        elif mode == 'set':
            cart = tools.change_quantity(cart['id'], product_id, quantity)
        else:
            cart = tools.remove_product(cart['id'], product_id)
        session.pop('checkout', None)
        return self.cart(tools, cart)

    def track(self, tools):
        """Latest order in progress (or the latest one); other orders in progress get buttons."""
        orders = tools.orders()
        if not orders:
            return Reply('Todavía no tenés pedidos confirmados. Usá /menu para hacer uno.', (MENU, HOME), (2,))
        active = [o for o in orders if o['status'] in ACTIVE]
        reply = order_text_reply(tools.status((active or orders)[0]['id']))
        if len(active) < 2:
            return reply
        others = active[1:]
        return Reply(reply.text + '\n\nTambién tenés en curso: ' + ', '.join(f"#{o['id']}" for o in others) + '.',
                     tuple((f"Estado #{o['id']}", f"status:{o['id']}") for o in others) + reply.buttons,
                     (1,) * len(others) + reply.layout)

    def track_during_checkout(self, tools, session, number=None):
        """Answer «¿cómo va mi pedido?» without leaving the purchase form or storing the phrase."""
        status = order_text_reply(tools.status(int(number))) if number else self.track(tools)
        checkout = session['checkout']
        fields = checkout['fields']
        if len(fields) < len(FIELDS):
            pending = self.prompt(FIELDS[len(fields)])
        elif checkout.get('repay'):
            pending = self.prompt('payment', back=True)
        else:
            pending = self.review(session)
        return Reply(f'{status.text}\n\n↩️ Seguimos con tu compra.\n{pending.text}', pending.buttons, pending.layout)

    def listing(self, tools, before=None):
        orders = tools.orders(before)
        if not orders:
            return Reply('No encontré más pedidos confirmados.')
        buttons = tuple((f"Estado #{o['id']}", f"status:{o['id']}") for o in orders)
        if len(orders) == 10:
            buttons += (('Pedidos anteriores', f"orders:{orders[-1]['id']}"),)
        return Reply('\n'.join(order_text(o) for o in orders), buttons)

    def command(self, tools, session, message, first_name=None):
        command, _, args = message.partition(' ')
        command = command.split('@', 1)[0].lower()
        if command != '/finalizar':
            session.pop('checkout', None)
        if command == '/start':
            notice = ('\nModo inteligente: algunos mensajes libres pueden enviarse al proveedor configurado. '
                      'Compartí los datos de entrega solo cuando el bot los solicite.' if self.provider else '')
            return Reply(greeting(first_name, self.skill('atencion')) + notice)
        if command == '/menu':
            return self.categories(tools)
        if command == '/pedido':
            draft = tools.create_draft()
            menu = self.categories(tools)
            return Reply(f"🛒 Empezamos tu pedido #{draft['id']}. {self.skill('pedidos')}\n\n{menu.text}",
                         menu.buttons, menu.layout)
        if command == '/carrito':
            return self.cart(tools)
        if command == '/mispedidos':
            return self.listing(tools)
        if command == '/estado':
            if re.fullmatch(r'[0-9]{1,19}', args.strip()):
                return order_text_reply(tools.status(int(args)))
            return Reply('Indicá el número de pedido. Ejemplo: /estado 12.')
        if command == '/cancelar':
            match = re.fullmatch(r'([0-9]{1,19})\s+(.+)', args.strip())
            if match:
                return Reply(tools.request_cancellation(int(match[1]), match[2]))
            cart = tools.cart()
            buttons = (('Descartar borrador', f"discard:{cart['id']}"),) if cart else ()
            return Reply(self.skill('cancelaciones'), buttons)
        if command == '/inicio':
            return self.home()
        if command == '/ayuda':
            return Reply(HELP, (HOME,))
        if command == '/finalizar':
            return self.checkout(tools, session)
        return Reply(self.skill('seguridad'))

    def callback(self, tools, session, data):
        if match := re.fullmatch(r'confirm:([0-9]{1,19}):([a-f0-9]{32})', data):
            order_id, key = int(match[1]), match[2]
            pending = session.get('checkout', {})
            if pending.get('key') == key and len(pending['fields']) == len(FIELDS):
                order = tools.confirm_order(order_id, key, pending['cart'], tuple(pending['fields']))
                session.pop('checkout', None)
                session.pop('slots', None)
            else:
                order = tools.confirm_order(order_id, key)
            return Reply(confirmation_text(order, self.transfer_info),
                         (('📦 Ver estado', f"status:{order['id']}"), HOME), (2,))
        checkout = session.get('checkout', {})
        ready = len(checkout.get('fields', [])) == len(FIELDS)
        if match := re.fullmatch(r'payment:(efectivo|transferencia)', data):
            if len(checkout.get('fields', [])) == 4 or (ready and checkout.get('repay')):
                return self.collect(session, match[1])
        if data in ('change:0', 'repay:0', 'review:0') and ready:
            if data == 'review:0':
                return self.review(session)
            if data == 'repay:0':
                checkout['repay'] = True
                return self.prompt('payment', back=True)
            return Reply('✏️ ¿Qué querés cambiar?', (('💳 Método de pago', 'repay:0'), ('🛒 Productos', 'cart:0'),
                                                     ('📝 Datos de entrega', f"checkout:{checkout['cart']['id']}"),
                                                     ('↩️ Volver al resumen', 'review:0')), (2, 1, 1))
        if match := re.fullmatch(r'add:([0-9]{1,19}):([0-9]{1,2})', data):
            if any(p['id'] == int(match[1]) for p in tools.products()):
                return self.edit(tools, session, 'add', int(match[1]), int(match[2]))
            sold = [p for p in tools.sold_out() if p['id'] == int(match[1])]
            return sold_out_reply(sold[0]['name']) if sold else Reply('Ese producto ya no está disponible.')
        if match := re.fullmatch(r'cat:([0-9]{1,3}):([0-9]{1,3})', data):
            session.pop('checkout', None)
            return self.menu(tools, int(match[1]), int(match[2]))
        if match := re.fullmatch(r'(inc|dec|del):([0-9]{1,19})', data):
            return self.step(tools, session, match[1], int(match[2]))
        if match := re.fullmatch(r'(home|cart|help|mine|stop):0', data):
            session.pop('checkout', None)
            if match[1] == 'cart':
                return self.cart(tools)
            if match[1] == 'help':
                return Reply(HELP, (HOME,))
            if match[1] == 'mine':
                return self.listing(tools)
            if match[1] == 'stop':
                cart = self.cart(tools)
                return Reply('Compra cancelada. Tu carrito sigue guardado.\n\n' + cart.text, cart.buttons, cart.layout)
            return self.home()
        if match := re.fullmatch(r'(menu|checkout|discard|status|orders):([0-9]{1,19})', data):
            action, number = match[1], int(match[2])
            if action == 'menu':
                session.pop('checkout', None)
                return self.categories(tools)  # Also answers buttons from the old flat menu.
            if action == 'checkout':
                return self.checkout(tools, session, number)
            if action == 'status':
                return order_text_reply(tools.status(number))
            if action == 'orders':
                return self.listing(tools, number)
            if action == 'discard':
                cart = tools.cart()
                if cart and cart['id'] == number:
                    result = tools.discard_draft(number)
                    session.pop('checkout', None)
                    session.pop('slots', None)
                    return Reply(result)
        return Reply('Ese botón ya venció. Abrí /menu o /carrito para seguir.')

    def reject(self, category, reason):
        log_block(self.orders.restaurant.path, 'cliente', category, reason)
        return Reply(rejection('cliente'), (MENU, CART, HOME), (2, 1))

    def product_names(self, tools):
        return [p['name'] for p in (*tools.products(), *tools.sold_out())]

    def unsafe_answer(self, tools, session, message, text):
        """Why a model text cannot be shown to this customer, or ''."""
        known = ' '.join((message, self.transfer_info or '', *map(str, session.get('slots', {}).values())))
        return output.blocked_reason(text, allowed_text=known, vocabulary=self.product_names(tools))

    def quick(self, tools, query):
        """Carta, prices and hours without the model, or None. `query` has no accents or punctuation."""
        if MENU_QUESTION.fullmatch(query):
            return self.categories(tools)
        if HOURS_QUESTION.fullmatch(query):
            hours = getattr(self.provider, 'opening_hours', None)
            text = hours() if callable(hours) else None
            if isinstance(text, str) and text:
                return Reply(f'🕒 Horarios de atención\n{text}', (MENU, CART, HOME), (2, 1))
        if match := PRICE_QUESTION.fullmatch(query):
            if found := product_matches(match[1], tools.products()):
                shown = found[:PAGE]
                buttons = tuple((f"➕ Agregar {p['name'][:32]}", f"add:{p['id']}:1") for p in shown)
                return Reply('💰 Precios de hoy\n' + '\n'.join(f"• {p['name'][:80]}: {cop(p['price'])}" for p in shown),
                             buttons + (MENU, CART), (1,) * len(buttons) + (2,))
            if sold := product_matches(match[1], tools.sold_out()):
                return sold_out_reply(sold[0]['name'])
        return None

    async def conversational(self, tools, session, message):
        """Handle free-form multi-slot ordering and RAG Q&A while keeping SQLite deterministic.

        Returns None when the model gives nothing usable, so the rules can still try.
        """
        catalog = tools.products()
        valid_ids = {p['id']: p for p in catalog}
        instructions = tuple(skill['instruction'] for skill in self.skills.values())
        timeout = getattr(self.provider, 'timeout', 35)
        result = await asyncio.wait_for(
            self.provider.converse(
                message=message,
                instructions=instructions,
                catalog=catalog,
                cart=tools.cart(),
                # Saved delivery data goes into the system prompt: never let it carry orders for the model.
                slots={k: '(guardado)' if injection_reason(str(v)) else v
                       for k, v in session.get('slots', {}).items()},
            ),
            timeout=timeout,
        )
        if not isinstance(result, dict):
            return None

        mutated, unasked = False, None
        for pid, qty in result.get('add') or ():
            if type(pid) is int and pid in valid_ids and type(qty) is int and 1 <= qty <= 99:
                if not output.mentions_product(message, valid_ids[pid]['name']):
                    unasked = (pid, qty)  # The customer did not name it: offer a button instead.
                    continue
                draft = tools.create_draft()
                tools.add_product(draft['id'], pid, qty)
                mutated = True
        for pid in (result.get('remove') or ()) if output.asks_removal(message) else ():
            cart = tools.cart()
            if cart and type(pid) is int and any(i['product_id'] == pid for i in cart['items']):
                tools.remove_product(cart['id'], pid)
                mutated = True

        slots = dict(session.get('slots') or {})
        incoming = result.get('slots') or {}
        errors = []
        for idx, field in enumerate(FIELDS):
            if field not in incoming or incoming[field] in (None, ''):
                continue
            raw = str(incoming[field]).strip()
            if field == 'notes' and normalized(raw) in ('sin observaciones', 'ninguna', 'no'):
                raw = ''
            if field == 'payment':
                raw = normalized(raw)
            probe = list(DEFAULTS)
            probe[idx] = raw
            try:
                slots[field] = checkout_details(*probe)[idx]
            except ValueError as err:
                errors.append(str(err))
        if slots:
            session['slots'] = slots

        cart = tools.cart()
        if cart and cart['items'] and sold_out_names(tools, cart):
            return self.cart(tools, cart)

        if cart and cart['items'] and all(slots.get(k) for k in ('name', 'phone', 'address', 'payment')) and not errors:
            fields = list(checkout_details(
                slots['name'], slots['phone'], slots['address'], slots.get('notes', ''), slots['payment']
            ))
            key = uuid4().hex
            session['checkout'] = {'cart': cart, 'fields': fields, 'key': key}
            return Reply(
                summary_text(cart, *fields) + '\n\n💬 Escribí «sí» o tocá ✅ Confirmar pedido para registrarlo.',
                (('✅ Confirmar pedido', f"confirm:{cart['id']}:{key}"),
                 ('✏️ Cambiar', 'change:0'), ('❌ Cancelar', 'stop:0')),
                (1, 2),
            )

        if mutated or incoming or errors:
            parts = []
            if errors:
                parts.append('⚠️ ' + ' '.join(errors))
            if cart and cart['items']:
                parts.append(cart_text(cart))
                missing = [lbl for k, lbl in SLOT_LABELS if not slots.get(k)]
                if missing:
                    parts.append('📝 Para registrarlo, decime tu ' + ', '.join(missing)
                                 + ' (o agregá otro producto).')
                return Reply('\n\n'.join(parts),
                             (('✅ Finalizar pedido', f"checkout:{cart['id']}"), MENU, CART), (1, 2))
            if parts:
                return Reply('\n\n'.join(parts) + '\n\nDecime qué productos querés pedir o mirá la carta.',
                             (MENU, HOME), (2,))

        text_reply = (result.get('text') or '').strip()
        if text_reply and (reason := self.unsafe_answer(tools, session, message, text_reply)):
            return self.reject('salida_bloqueada', reason)
        proposal = result.get('proposal') or unasked
        if unasked and not result.get('proposal'):
            text_reply = ''  # The model's text may claim it already added the product.
        if proposal and len(proposal) == 2:
            pid, qty = proposal
            if type(pid) is int and pid in valid_ids and type(qty) is int and 1 <= qty <= 99:
                product = valid_ids[pid]
                label = f"➕ Agregar {qty} × {product['name'][:32]}"
                body = text_reply or f"¿Querés agregar {qty} × {product['name'][:80]}?"
                return Reply(body, ((label, f"add:{pid}:{qty}"), MENU, CART), (1, 2))
        if text_reply:
            return Reply(text_reply, (MENU, CART, HOME), (2, 1))
        return Reply(self.skill('seguridad'))

    async def natural(self, tools, session, message, notify=None):
        query = normalized(message)
        if match := re.fullmatch(r'(?:estado(?: del pedido)?|pedido)\s+#?([0-9]{1,19})', query):
            return self.command(tools, session, f'/estado {match[1]}')
        if match := re.fullmatch(r'cancelar(?: pedido)?\s+#?([0-9]{1,19})\s+(.+)', message, re.I):
            return self.command(tools, session, f'/cancelar {match[1]} {match[2]}')
        query = ' '.join(re.findall(r'[a-z0-9]+', query))  # Ignore emojis and punctuation in product text.
        if match := TRACK.fullmatch(query):
            return order_text_reply(tools.status(int(match[1]))) if match[1] else self.track(tools)
        if self.provider is not None:  # Scope is decided by rules before any model sees the message.
            verdict = classify(message, 'cliente', self.product_names(tools))
            if not verdict.allowed:
                return self.reject(verdict.category, verdict.reason)
            if reply := self.quick(tools, query):
                return reply
        asked_model, note = False, None
        if getattr(self.provider, 'supports_conversational', False) and len(message) <= 300:
            try:
                if notify:
                    await notify()
                if reply := await self.conversational(tools, session, message):
                    return reply
                asked_model = True  # It had nothing to say: do not ask again, just try the rules.
            except Exception as error:
                # Graceful fallback to deterministic rules. A slow or busy model is not asked twice.
                note = unavailable_text(error)
                asked_model = note is not None
        mode, quantity, product = 'add', 1, None
        if match := re.fullmatch(r'(?:cambiar|dejar)(?: a)?\s+([0-9]+)\s+(.+)', query):
            mode, quantity, product = 'set', int(match[1]), match[2]
        elif match := re.fullmatch(r'(?:quitar|eliminar)\s+(.+)', query):
            mode, quantity, product = 'remove', 0, match[1]
        elif match := re.fullmatch(r'(?:(?:agrega|agregar|agregame|quiero|dame)\s+)?([0-9]+)\s+(.+)', query):
            quantity, product = int(match[1]), match[2]
        elif match := re.fullmatch(r'(?:agrega|agregar|agregame|quiero|dame)\s+(.+)', query):
            product = match[1]
        elif re.fullmatch(r'[a-z ]{2,100}', query) and any(
                product_matches(query, items) for items in (tools.products(), tools.sold_out())):
            product = query  # Only a product name, e.g. «pollo entero»: add one unit.
        catalog = tools.products()
        cart = tools.cart() if mode in ('set', 'remove') else None
        source = list({i['product_id']: {'id': i['product_id'], 'name': i['name']} for i in cart['items']}.values()) if cart else catalog
        unrecognized_product = bool(product and re.fullmatch(r'[a-z ]{2,100}', product))
        if unrecognized_product:
            matches = product_matches(product, source)
            if len(matches) == 1:
                return self.edit(tools, session, mode, matches[0]['id'], quantity)
            if matches:
                return Reply('¿A cuál producto te referís? ' + ', '.join(p['name'][:80] for p in matches[:8]) + '.')
            if mode == 'add' and (sold := product_matches(product, tools.sold_out())):
                return sold_out_reply(sold[0]['name'])
        if self.provider is not None and not asked_model and len(message) <= 300:
            try:
                if notify:
                    await notify()
                instructions = tuple(skill['instruction'] for skill in self.skills.values())
                timeout = getattr(self.provider, 'timeout', 4)
                intent = validate_intent(await asyncio.wait_for(self.provider.interpret(
                    message=message, instructions=instructions, catalog=catalog), timeout=timeout), catalog)
            except Exception as error:
                intent = None  # Intent provider is optional; do not log raw errors or message content.
                note = unavailable_text(error)
            if intent:
                if intent['action'] == 'menu':
                    return self.categories(tools)
                if intent['action'] == 'help':
                    return Reply(HELP)
                if intent['action'] == 'cart':
                    return self.cart(tools)
                if intent['action'] == 'answer':
                    if reason := self.unsafe_answer(tools, session, message, intent['text']):
                        return self.reject('salida_bloqueada', reason)
                    if 'product_id' in intent:
                        product = next(p for p in catalog if p['id'] == intent['product_id'])
                        label = f"➕ Agregar {intent['quantity']} × {product['name'][:32]}"
                        return Reply(intent['text'],
                                     ((label, f"add:{product['id']}:{intent['quantity']}"), MENU, CART), (1, 2))
                    return Reply(intent['text'], (MENU, CART, HOME), (2, 1))
                product = next(p for p in catalog if p['id'] == intent['product_id'])
                return Reply(f"¿Querés agregar {intent['quantity']} × {product['name'][:80]}?",
                             (('Agregar al carrito', f"add:{product['id']}:{intent['quantity']}"),))
        if unrecognized_product:
            return Reply('No pude identificar ese producto. Usá /menu o indicá el nombre de la carta.')
        if note:
            return Reply(note, (MENU, CART, HOME), (2, 1))
        return Reply(self.skill('seguridad'))

    async def respond(self, sender, session, *, message='', callback=None, first_name=None, notify=None):
        tools = CustomerTools(self.orders, sender)
        try:
            if callback is not None:
                return self.callback(tools, session, callback)
            message = message.strip()
            if len(message) > 500:
                return Reply('El mensaje es demasiado largo. Usá hasta 500 caracteres.')
            if message.startswith('/') or message in BUTTONS:
                return self.command(tools, session, BUTTONS.get(message, message), first_name)
            if 'checkout' in session:
                if not message:
                    return Reply('Escribí el dato solicitado o usá /carrito para volver.')
                word = normalized(message)
                checkout = session['checkout']
                if (getattr(self.provider, 'supports_conversational', False)
                        and len(checkout['fields']) == len(FIELDS) and not checkout.get('repay')):
                    phrase = ' '.join(re.findall(r'[a-z0-9]+', word))
                    if phrase in AFFIRMATIVE:
                        order = tools.confirm_order(
                            checkout['cart']['id'], checkout['key'], checkout['cart'], tuple(checkout['fields'])
                        )
                        session.pop('checkout', None)
                        session.pop('slots', None)
                        return Reply(confirmation_text(order, self.transfer_info),
                                     (('📦 Ver estado', f"status:{order['id']}"), HOME), (2,))
                    if phrase in NEGATIVE:
                        session.pop('checkout', None)
                        return Reply('Pedido sin confirmar. Decime qué querés cambiar o usá /carrito.',
                                     (CART, MENU), (2,))
                if word in STOP_WORDS:
                    return self.callback(tools, session, 'stop:0')
                if alias := ALIASES.get(word):  # «ayuda», «carta»… are requests, not delivery data.
                    return self.command(tools, session, alias, first_name)
                if match := TRACK.fullmatch(' '.join(re.findall(r'[a-z0-9]+', word))):
                    return self.track_during_checkout(tools, session, match[1])
                return self.collect(session, message)
            if alias := ALIASES.get(normalized(message)):
                return self.command(tools, session, alias, first_name)
            return await self.natural(tools, session, message, notify)
        except ValueError as error:
            explanation = str(error)
            if explanation.startswith(('Expected ', 'Record not found', 'Discount exceeds', 'Only ', 'Cannot ')):
                explanation = 'No pude aplicar la operación. Revisá la carta, los datos o el número de pedido.'
            return Reply(explanation)


def sold_out_names(tools, cart):
    sold = {p['id'] for p in tools.sold_out()}
    return [i['name'][:80] for i in cart['items'] if i['product_id'] in sold]


def sold_out_reply(name):
    return Reply(f'😔 Por ahora se nos agotó {name[:80]}. Mirá otras opciones en la carta.', (MENU, CART), (2,))


def order_text_reply(order):
    return Reply(status_detail(order), (('🔄 Actualizar', f"status:{order['id']}"), ('📦 Mis pedidos', 'mine:0'),
                                        HOME), (1, 2))
