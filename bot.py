import asyncio
import logging

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

from src.config import ALLOWED_USERS, BOT_TOKEN, DATA_DIR, MES_URL, OWNER_ID, TG_PROXY
from src.handlers import farm, people, upload
from src.middlewares.access import AccessMiddleware
from src.services.monitor import Monitor
from src.services.notifier import Notifier
from src.storage import Storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def build(bot, session, storage):
    notifier = Notifier(bot, session, storage)
    dispatcher = Dispatcher(session=session, store=storage, notifier=notifier)
    access = AccessMiddleware(storage)
    dispatcher.message.outer_middleware(access)
    dispatcher.callback_query.outer_middleware(access)
    # upload последним: он отвечает на всё, что не подошло другим
    for module in (farm, people, upload):
        dispatcher.include_router(module.router)
    return dispatcher, notifier


async def main():
    if not BOT_TOKEN or not OWNER_ID:
        raise SystemExit("Заполните BOT_TOKEN и USER_ID в .env")
    storage = Storage(DATA_DIR / "bot.json", OWNER_ID, ALLOWED_USERS)
    bot = Bot(BOT_TOKEN, session=AiohttpSession(proxy=TG_PROXY) if TG_PROXY else None,
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    async with aiohttp.ClientSession() as session:
        dispatcher, notifier = build(bot, session, storage)
        await bot.set_my_commands([BotCommand(command="farm", description="Ферма"),
                                   BotCommand(command="settings", description="Уведомления")])
        watcher = asyncio.create_task(Monitor(session, storage, notifier).run())
        logger.info("Бот запущен, MES %s", "подключена" if MES_URL else "не подключена")
        try:
            await dispatcher.start_polling(bot)
        finally:
            watcher.cancel()


if __name__ == "__main__":
    asyncio.run(main())
