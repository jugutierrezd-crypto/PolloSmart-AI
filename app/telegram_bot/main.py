"""Run the PolloSmart Telegram bot via long polling."""
import asyncio
import logging
import re
import os
import sqlite3
from contextlib import suppress

from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters

from app.agents.customer.openai_compatible import OpenAICompatible
from app.database.sqlite import configured_db_path, initialize
from app.services.customer_orders import CustomerOrders
from app.services.restaurant import Restaurant
from app.telegram_bot.conversations import CustomerConversation
from app.telegram_bot.handlers import handle, handle_attachment, handle_error
from app.telegram_bot.outbox import deliver_pending


def build_application(token, db_path, delivery_fee=5000, provider=None, transfer_info=None, receipts_chat=None):
    conversation = CustomerConversation(CustomerOrders(Restaurant(db_path), delivery_fee), provider, transfer_info)
    outbox_task = None

    async def drain(app):
        while True:
            try:
                await deliver_pending(db_path, app.bot.send_message)
            except sqlite3.OperationalError:
                logging.getLogger(__name__).warning('No se pudo procesar la cola de Telegram; se reintentará.')
            await asyncio.sleep(2)

    async def start_outbox(app):
        nonlocal outbox_task
        outbox_task = asyncio.create_task(drain(app))

    async def stop_outbox(app):
        if outbox_task is not None:
            outbox_task.cancel()
            with suppress(asyncio.CancelledError):
                await outbox_task

    app = (Application.builder().token(token).concurrent_updates(False)
           .post_init(start_outbox).post_stop(stop_outbox).build())
    app.bot_data['conversation'] = conversation
    app.bot_data['receipts_chat'] = receipts_chat  # Restaurant chat that receives copies of receipts.
    app.add_handler(CallbackQueryHandler(handle))
    app.add_handler(MessageHandler(filters.TEXT, handle))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, handle_attachment))
    app.add_error_handler(handle_error)
    return app


def receipts_chat_id(value):
    """Telegram chat ID (negative for groups) or None when empty or invalid."""
    value = value.strip()
    return int(value) if re.fullmatch(r'-?[0-9]{1,19}', value) and int(value) != 0 else None


def build_rag_provider():
    """Construct the local Ollama + ChromaDB Agentic RAG provider (lazy import).

    Nothing is loaded here: the model, the embeddings and the index are opened on the first question that
    needs them, and the PDF is only reindexed when it changed.
    """
    from app.agents.customer.agentic_rag import (
        BOT_TIMEOUT, DEFAULT_CHROMA_DIR, DEFAULT_EMBED_MODEL, DEFAULT_LLM_MODEL, DEFAULT_OLLAMA_URL, DEFAULT_PDF,
        KnowledgeBase, OllamaAgenticRAG,
    )
    from app.agents.runtime import Limits
    base_url = os.getenv('POLLOSMART_OLLAMA_URL', DEFAULT_OLLAMA_URL)
    kb = KnowledgeBase(
        pdf_path=os.getenv('POLLOSMART_RAG_PDF', str(DEFAULT_PDF)),
        persist_dir=os.getenv('POLLOSMART_CHROMA_DIR', str(DEFAULT_CHROMA_DIR)),
        embed_model=os.getenv('POLLOSMART_EMBED_MODEL', DEFAULT_EMBED_MODEL),
        base_url=base_url,
        timeout=Limits.from_env(timeout=BOT_TIMEOUT).timeout,
    )
    if not kb.pdf_path.is_file():
        raise FileNotFoundError(f'No se encontró el PDF de conocimiento: {kb.pdf_path}')
    return OllamaAgenticRAG(
        kb,
        model=os.getenv('POLLOSMART_OLLAMA_MODEL', DEFAULT_LLM_MODEL),
        base_url=base_url,
    )


def main():
    # Third-party logs can include Bot API URLs (which embed the token).
    handler = logging.StreamHandler()
    handler.addFilter(lambda record: record.name in ('app.telegram_bot.handlers', __name__))
    logging.basicConfig(handlers=[handler], level=logging.WARNING, force=True)
    token = os.getenv('TELEGRAM_BOT_TOKEN')
    if not token or not token.strip():
        raise SystemExit('Configurá TELEGRAM_BOT_TOKEN antes de iniciar el bot.')
    try:
        path = configured_db_path()
        fee = int(os.getenv('POLLOSMART_DELIVERY_FEE', '5000'))
        mode = os.getenv('POLLOSMART_AI_MODE', 'deterministic')
        if mode not in ('deterministic', 'intelligent', 'rag'):
            raise ValueError('Invalid mode')
        if mode == 'intelligent':
            provider = OpenAICompatible(os.environ['POLLOSMART_AI_ENDPOINT'], os.environ['POLLOSMART_AI_MODEL'],
                                        os.getenv('POLLOSMART_AI_KEY'))
        elif mode == 'rag':
            provider = build_rag_provider()
        else:
            provider = None
        transfer_info = os.getenv('POLLOSMART_TRANSFER_INFO', '').strip() or None
        if transfer_info is None:
            logging.getLogger(__name__).warning('POLLOSMART_TRANSFER_INFO no está configurada; el bot usará un texto genérico para transferencias.')
        receipts_chat = receipts_chat_id(os.getenv('POLLOSMART_RECEIPTS_CHAT_ID', ''))
        if receipts_chat is None:
            logging.getLogger(__name__).warning('POLLOSMART_RECEIPTS_CHAT_ID no está configurada o no es válida; '
                                                'los comprobantes solo se registran en el panel.')
        app = build_application(token.strip(), path, fee, provider, transfer_info, receipts_chat)
        initialize(path)
        app.run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])
    except Exception:
        raise SystemExit('No se pudo iniciar el bot. Revisá la configuración, la base y la conexión.') from None


if __name__ == '__main__':
    main()
