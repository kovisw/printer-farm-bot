"""Файл .gcode можно прислать в любой момент, бот сам спросит, куда его."""

from html import escape
import logging
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

from src import keyboards, texts
from src.client import mes, moonraker
from src.config import MES_URL, PRINTERS
from src.handlers.common import show

logger = logging.getLogger(__name__)
router = Router()
LIMIT = 20 * 1024 * 1024
files = {}      # ключ кнопок: файл. После перезапуска бота файл присылают заново


@router.message(F.document)
async def on_file(message: Message):
    document = message.document
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", document.file_name or "").lstrip(".")
    if not name.lower().endswith(".gcode"):
        return await message.answer("Я печатаю только файлы <b>.gcode</b>.")
    if (document.file_size or 0) > LIMIT:
        return await message.answer("Файл больше 20 МБ, Telegram такой боту не отдаёт. Загрузите его через MES или Fluidd.")
    while len(files) >= 50:
        files.pop(next(iter(files)))
    token = secrets.token_hex(4)
    files[token] = {"id": document.file_id, "name": name, "owner": message.from_user.id}
    await message.answer(f"📄 <b>{escape(name)}</b>\nНа какой принтер?", reply_markup=keyboards.choose_printer(token))


async def find(callback):
    action, token, *rest = callback.data.split(":")
    file = files.get(token)
    if file is None or file["owner"] != callback.from_user.id:
        await callback.answer("Этот файл я уже забыл. Пришлите его ещё раз.", show_alert=True)
        return action, token, None, None
    return action, token, rest[0] if rest else None, file


@router.callback_query(F.data.startswith("forget:"))
async def cb_forget(callback: CallbackQuery):
    files.pop(callback.data.split(":")[1], None)
    await callback.answer()
    await show(callback.message, "Хорошо, ничего не запускаю.", None)


@router.callback_query(F.data.startswith("to:"))
async def cb_printer(callback: CallbackQuery):
    _, token, printer, file = await find(callback)
    if file:
        await callback.answer()
        await show(callback.message, f"📄 <b>{escape(file['name'])}</b>\nПринтер: {texts.name(printer)}",
                   keyboards.choose_action(token, printer))


@router.callback_query(F.data.startswith("load:") | F.data.startswith("print:"))
async def cb_upload(callback: CallbackQuery, bot: Bot, session):
    action, token, printer, file = await find(callback)
    if not file:
        return
    title, snapshot = texts.name(printer), await moonraker.read(session, printer)
    if not snapshot.online:
        return await callback.answer(f"{title}: нет связи", show_alert=True)
    if snapshot.busy and (action == "print" or snapshot.filename == file["name"]):
        return await callback.answer(f"{title} сейчас печатает" + (" этот файл" if action == "load" else ""), show_alert=True)
    await callback.answer()
    await show(callback.message, f"⏳ Загружаю на {title}…\n{escape(file['name'])}", None)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "file.gcode"
        try:
            await bot.download(file["id"], path)
            problem = await moonraker.upload(session, printer, path, file["name"])
        except (TelegramAPIError, *moonraker.ERRORS) as error:
            logger.warning("Файл из Telegram: %s", type(error).__name__)
            problem = "не удалось скачать файл из Telegram"
    if problem:
        return await show(callback.message, f"⚠️ <b>Не загрузилось на {title}</b>\n{escape(problem)}",
                          keyboards.choose_action(token, printer))
    if action == "load":
        files.pop(token, None)
        return await show(callback.message, f"✅ <b>Файл на {title}</b>\n{escape(file['name'])}", None)
    file["loaded"] = printer
    await ask_launch(callback.message, token, printer, file, session)


async def ask_launch(message, token, printer, file, session):
    """Перед запуском человек смотрит на стол. Занятый стол и стол без пластины не запускаем."""
    title, result = texts.name(printer), "unclear"
    text = f"📷 <b>{title}: стол чистый?</b>\nПосмотрите на фото и запускайте."
    try:
        if not MES_URL:
            raise mes.MesError("не подключена")
        check = await mes.bed_check(session, title)
        photo, result, text = check["photo"], check["result"], texts.bed(title, check)
    except mes.MesError:
        photo = await moonraker.photo(session, printer)
    if not photo:
        text = f"🟡 <b>{title}: камера не ответила</b>\nЗапускайте, только если стоите у принтера и видите чистый стол."
    await show(message, f"{text}\n\nФайл: {escape(file['name'])}",
               keyboards.launch(token, printer, result in ("clean", "unclear")), photo)


@router.callback_query(F.data.startswith("look:"))
async def cb_look(callback: CallbackQuery, session):
    _, token, printer, file = await find(callback)
    if file:
        await callback.answer("Смотрю на стол…")
        await ask_launch(callback.message, token, printer, file, session)


@router.callback_query(F.data.startswith("go:"))
async def cb_go(callback: CallbackQuery, session):
    _, token, printer, file = await find(callback)
    if not file:
        return
    title, snapshot = texts.name(printer), await moonraker.read(session, printer)
    if not snapshot.online or snapshot.busy or file.get("loaded") != printer:
        return await callback.answer(f"{title} сейчас занят или без связи. Ничего не запускал.", show_alert=True)
    files.pop(token, None)      # второе нажатие не должно запустить печать ещё раз
    await callback.answer("Запускаю…")
    problem = await moonraker.start(session, printer, file["name"])
    text = f"⚠️ <b>{title}: не запустилось</b>\n{escape(problem)}" if problem else f"🚀 <b>{title}: печать запущена</b>"
    await show(callback.message, f"{text}\n{escape(file['name'])}", keyboards.rows([keyboards.button(f"Открыть {title}", f"p:{printer}")]))


@router.callback_query()
async def old_button(callback: CallbackQuery):
    await callback.answer("Это кнопка прежней версии бота. Откройте ферму заново: /farm", show_alert=True)


@router.message()
async def anything_else(message: Message):
    await message.answer("Открыть ферму: /farm\nУведомления: /settings\nПечать: просто пришлите файл .gcode")
