"""Adapter for private messages from verified Telegram senders."""
import logging
import re

from telegram.constants import ChatType
from telegram.error import BadRequest, TelegramError

from app.agents.runtime import PROCESSING
from app.telegram_bot.keyboards import HOME, inline
from app.telegram_bot.messages import cop
from app.tools.customer_tools import CustomerTools


async def handle(update, context):
    query = update.callback_query
    chat, sender, message = update.effective_chat, update.effective_user, update.effective_message
    if query:
        try:
            await query.answer()
        except TelegramError:
            # An expired acknowledgement must not prevent an idempotent retry.
            pass
    if not (chat and sender and message and chat.type == ChatType.PRIVATE and not sender.is_bot):
        return
    if query and not isinstance(query.data, str):
        return
    conversation = context.bot_data['conversation']

    async def processing():  # Sent only right before a model call, which can take a while.
        try:
            await message.reply_text(PROCESSING)
        except TelegramError:
            pass

    reply = await conversation.respond(sender.id, context.user_data, message=message.text or '',
                                       callback=query.data if query else None,
                                       first_name=getattr(sender, 'first_name', None), notify=processing)
    markup = inline(reply.buttons, reply.layout) if reply.buttons else None
    if query:
        try:
            # Replace the message that held the button instead of adding another one to the chat.
            await query.edit_message_text(reply.text, reply_markup=markup)
            return
        except BadRequest as error:
            if 'not modified' in str(error).lower():
                return
        except TelegramError:
            pass  # Too old, deleted or inaccessible: send a new message instead.
    await message.reply_text(reply.text, reply_markup=markup or HOME)


async def handle_error(update, context):
    # PTB/HTTP exceptions can contain URLs, request data or message text.
    logging.getLogger(__name__).warning('No se pudo procesar un evento de Telegram.')
    message = getattr(update, 'effective_message', None)
    chat = getattr(update, 'effective_chat', None)
    if message is not None and chat is not None and chat.type == ChatType.PRIVATE:
        try:
            await message.reply_text('Ocurrió un problema. Intentá nuevamente en unos segundos.')
        except TelegramError:
            pass


ATTACHMENT_REPLY = ('📎 Ese tipo de archivo no lo puedo recibir. Si pagaste por transferencia, enviá el '
                    'comprobante como foto o PDF.')
NO_ORDER_REPLY = ('📎 No encontré un pedido tuyo con pago pendiente para este comprobante. Si ya confirmaste '
                  'el pedido, reenviá la foto escribiendo su número en el texto (por ejemplo «pedido 12»).')


def attachment(message):
    """(kind, file_id, unique_id) for a photo, an image or a PDF; None for anything else."""
    if getattr(message, 'photo', None):
        largest = message.photo[-1]
        return 'foto', largest.file_id, largest.file_unique_id
    document = getattr(message, 'document', None)
    mime = getattr(document, 'mime_type', None) or ''
    if document and (mime.startswith('image/') or mime == 'application/pdf'):
        return 'documento', document.file_id, document.file_unique_id
    return None


async def handle_attachment(update, context):
    """Receipt photo or PDF: link it to the sender's unpaid order and copy it to the restaurant's chat."""
    chat, sender, message = update.effective_chat, update.effective_user, update.effective_message
    if not (chat and sender and message and chat.type == ChatType.PRIVATE and not sender.is_bot):
        return
    found = attachment(message)
    if found is None:
        await message.reply_text(ATTACHMENT_REPLY, reply_markup=HOME)
        return
    number = re.search(r'#?\b([0-9]{1,19})\b', getattr(message, 'caption', None) or '')
    tools = CustomerTools(context.bot_data['conversation'].orders, sender.id)
    try:
        receipt = tools.attach_receipt(*found[1:], found[0], int(number[1]) if number else None)
    except ValueError as error:
        await message.reply_text(str(error), reply_markup=HOME)
        return
    if receipt is None:
        await message.reply_text(NO_ORDER_REPLY, reply_markup=HOME)
        return
    order_id = receipt['order_id']
    if not receipt['new']:
        await message.reply_text(f'📎 Ya teníamos este comprobante para el pedido #{order_id}.', reply_markup=HOME)
        return
    await message.reply_text(f"📎 Recibimos tu comprobante para el pedido #{order_id} ({cop(receipt['total'])}). "
                             'El restaurante lo va a revisar: el pago se confirma cuando lo verifique.',
                             reply_markup=HOME)
    target = context.bot_data.get('receipts_chat')
    if target is None:
        return  # The panel still shows that a receipt arrived.
    try:
        # A new caption: the customer's own text is not forwarded.
        await context.bot.copy_message(chat_id=target, from_chat_id=chat.id, message_id=message.message_id,
                                       caption=f"Comprobante · pedido #{order_id} · total {cop(receipt['total'])}")
    except TelegramError:
        logging.getLogger(__name__).warning('No se pudo reenviar un comprobante al chat del restaurante.')
        return
    tools.receipt_forwarded(receipt['receipt_id'])
