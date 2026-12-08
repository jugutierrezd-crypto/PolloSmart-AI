"""Adapter for private messages from verified Telegram senders."""
import logging

from telegram.constants import ChatType
from telegram.error import BadRequest, TelegramError

from app.telegram_bot.keyboards import HOME, inline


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
    reply = await conversation.respond(sender.id, context.user_data, message=message.text or '',
                                       callback=query.data if query else None,
                                       first_name=getattr(sender, 'first_name', None))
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


ATTACHMENT_REPLY = ('📎 Por ahora no puedo recibir fotos ni archivos. Si pagaste por transferencia, enviá el '
                    'comprobante al restaurante según las indicaciones que te dimos. Tu pedido sigue registrado.')


async def handle_attachment(update, context):
    """Photos and files (e.g. a transfer receipt) are not stored: explain instead of staying silent."""
    chat, sender, message = update.effective_chat, update.effective_user, update.effective_message
    if not (chat and sender and message and chat.type == ChatType.PRIVATE and not sender.is_bot):
        return
    await message.reply_text(ATTACHMENT_REPLY, reply_markup=HOME)
