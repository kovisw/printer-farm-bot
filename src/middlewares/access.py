"""Пускаем только людей из списка. Новый человек просит доступ, решает владелец."""

from html import escape
import logging

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery

from src import keyboards

logger = logging.getLogger(__name__)


def person(user):
    return user.full_name + (f" (@{user.username})" if user.username else "")


class AccessMiddleware(BaseMiddleware):
    def __init__(self, storage):
        self.storage = storage

    async def __call__(self, handler, event, data):
        user = event.from_user
        message = event.message if isinstance(event, CallbackQuery) else event
        if user is None or message is None or message.chat.type != "private":
            return None
        known = self.storage.user(user.id)
        if known is not None:
            if known["name"] != person(user):
                self.storage.set(user.id, name=person(user))
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer("Доступ к боту теперь по списку. Напишите /start, владелец получит запрос.", show_alert=True)
        elif self.storage.request(user.id, person(user)):
            await event.answer("🔑 <b>Бот закрыт для посторонних</b>\nЯ отправил запрос владельцу. Когда он вас пустит, я напишу.")
            try:
                await data["bot"].send_message(
                    self.storage.owner, f"🔑 <b>{escape(person(user))} просит доступ</b>\n"
                    f"Сможет смотреть камеры, ставить на паузу, отменять и запускать печать.\n\nID <code>{user.id}</code>",
                    reply_markup=keyboards.request(user.id))
            except TelegramAPIError as error:
                logger.warning("Запрос доступа не дошёл до владельца: %s", error)
        return None
