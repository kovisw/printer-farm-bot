"""Отправка: уведомления всем, у кого они включены, и живой экран фермы."""

import logging
import time

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import BufferedInputFile

from src import keyboards, texts
from src.client import mes, moonraker
from src.config import PRINTERS
from src.services.monitor import sound

logger = logging.getLogger(__name__)
LIVE_SECONDS = 15 * 60      # сколько открытый экран фермы обновляется сам
WITH_PHOTO = ("done", "feed", "error", "cancelled", "paused", "no_filament")


class Notifier:
    def __init__(self, bot, session, storage):
        self.bot = bot
        self.session = session
        self.storage = storage
        self.screens = {}       # чат: (сообщение, показывать до, последний текст)

    async def send(self, recipients, text, markup, photo=None):
        """recipients: {кому: со звуком ли}. Фото загружается в Telegram один раз."""
        for user_id, loud in recipients.items():
            try:
                if photo:
                    file = photo if isinstance(photo, str) else BufferedInputFile(photo, "camera.jpg")
                    message = await self.bot.send_photo(user_id, file, caption=text, reply_markup=markup,
                                                        disable_notification=not loud)
                    photo = message.photo[-1].file_id
                else:
                    await self.bot.send_message(user_id, text, reply_markup=markup, disable_notification=not loud)
            except TelegramForbiddenError:
                logger.info("Пользователь остановил бота, уведомление не доставлено")
            except TelegramAPIError as error:
                logger.warning("Уведомление не отправлено: %s", error)

    async def event(self, event, now):
        recipients = {int(user_id): loud for user_id, user in list(self.storage.users.items())
                      if (loud := sound(user, event, now)) is not None}
        if not recipients:
            return
        photo = await moonraker.photo(self.session, event.printer) if event.kind in WITH_PHOTO else None
        await self.send(recipients, texts.event(event, now), keyboards.event(event), photo)

    async def bed(self, printer):
        """На экране нажали «ОК», и MES сейчас начнёт работу из очереди: показать стол, если камера не уверена.

        Когда печать запускают руками, очередь пуста и фото не нужно.
        """
        recipients = {int(user_id): False for user_id, user in list(self.storage.users.items()) if user["notify"] == "all"}
        if not recipients:
            return
        title = PRINTERS[printer]["name"]
        try:
            if not await mes.has_work(self.session, title):
                return
            check = await mes.bed_check(self.session, title)
        except mes.MesError as error:
            logger.warning("Проверка стола %s: %s", title, error)
            return
        if check["result"] == "clean":
            return
        snapshot = await moonraker.read(self.session, printer)
        if check["result"] in ("no_plate", "occupied"):
            recipients = dict.fromkeys(recipients, True)
        await self.send(recipients, texts.bed(title, check) + "\nНа экране принтера уже нажали «ОК».",
                        keyboards.bed(printer, keyboards.job_number(snapshot), check["result"]), check["photo"])

    def refine(self, snapshots):
        """Принтер после печати сам переходит в ожидание. Деталь на столе, пока на экране не нажали «ОК»."""
        for printer, snapshot in snapshots.items():
            if snapshot.state == "standby" and self.storage.data["beds"].get(PRINTERS[printer]["name"]) == "waiting":
                snapshot.state = "complete"
        return snapshots

    def watch(self, message, text):
        self.screens[message.chat.id] = message.message_id, time.time() + LIVE_SECONDS, text

    def forget(self, chat_id):
        self.screens.pop(chat_id, None)

    async def refresh(self, snapshots, now):
        for chat_id, (message_id, until, shown) in list(self.screens.items()):
            if now > until or not self.storage.user(chat_id):
                self.forget(chat_id)
                continue
            text = texts.farm(snapshots, now)
            if text == shown:
                continue
            try:
                await self.bot.edit_message_text(text, chat_id=chat_id, message_id=message_id,
                                                 reply_markup=keyboards.farm(snapshots, chat_id == self.storage.owner))
            except TelegramAPIError:
                self.forget(chat_id)
            else:
                if self.screens.get(chat_id, (None,))[0] == message_id:
                    self.screens[chat_id] = message_id, until, text
