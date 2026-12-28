from html import escape
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from src import keyboards, texts
from src.client import mes, moonraker
from src.config import MES_URL, PRINTERS
from src.handlers.common import show

router = Router()


async def open_farm(message, user_id, session, store, notifier, new=False):
    snapshots, now = notifier.refine(await moonraker.read_all(session)), time.time()
    text, markup = texts.farm(snapshots, now), keyboards.farm(snapshots, user_id == store.owner)
    screen = await message.answer(text, reply_markup=markup) if new else await show(message, text, markup)
    notifier.watch(screen, text)


async def open_printer(message, printer, session, notifier, note=""):
    notifier.forget(message.chat.id)
    snapshot = notifier.refine({printer: await moonraker.read(session, printer)})[printer]
    photo = await moonraker.photo(session, printer) if snapshot.online else None
    text = (note + "\n\n" if note else "") + texts.printer(printer, snapshot, time.time())
    await show(message, text, keyboards.printer(printer, snapshot), photo)


@router.message(CommandStart())
@router.message(Command("farm", "menu"))
async def cmd_farm(message: Message, session, store, notifier):
    await open_farm(message, message.from_user.id, session, store, notifier, new=True)


@router.callback_query(F.data == "farm")
async def cb_farm(callback: CallbackQuery, session, store, notifier):
    await callback.answer()
    await open_farm(callback.message, callback.from_user.id, session, store, notifier)


@router.callback_query(F.data.startswith("p:"))
async def cb_printer(callback: CallbackQuery, session, notifier):
    await callback.answer("Снимаю…")
    await open_printer(callback.message, callback.data.split(":")[1], session, notifier)


@router.callback_query(F.data.startswith("pause:") | F.data.startswith("resume:"))
async def cb_pause(callback: CallbackQuery, session, notifier):
    action, printer = callback.data.split(":")
    snapshot = await moonraker.read(session, printer)
    if snapshot.state != ("printing" if action == "pause" else "paused"):
        await callback.answer("Состояние уже другое, обновил экран.")
        return await open_printer(callback.message, printer, session, notifier)
    await callback.answer("Отправляю…")
    problem = await moonraker.command(session, printer, action)
    note = f"⚠️ Не получилось: {problem}." if problem else "Команда принята." 
    await open_printer(callback.message, printer, session, notifier, note)


@router.callback_query(F.data.startswith("stop:"))
async def cb_stop(callback: CallbackQuery, session, notifier):
    _, printer, number = callback.data.split(":")
    notifier.forget(callback.message.chat.id)
    snapshot = await moonraker.read(session, printer)
    if not snapshot.busy or keyboards.job_number(snapshot) != number:
        await callback.answer("Эта печать уже закончилась.")
        return await open_printer(callback.message, printer, session, notifier)
    await callback.answer()
    text = (f"🛑 <b>Отменить печать на {texts.name(printer)}?</b>\n{texts.model(snapshot.filename)}\n"
            f"{texts.bar(snapshot.progress)}\n\nПродолжить её потом не получится.")
    await show(callback.message, text, keyboards.confirm_stop(printer, number), await moonraker.photo(session, printer))


@router.callback_query(F.data.startswith("stopyes:"))
async def cb_stop_confirmed(callback: CallbackQuery, session, notifier):
    _, printer, number = callback.data.split(":")
    snapshot = await moonraker.read(session, printer)
    if not snapshot.busy or keyboards.job_number(snapshot) != number:
        await callback.answer("Эта печать уже закончилась. Ничего не отменял.", show_alert=True)
        return await open_printer(callback.message, printer, session, notifier)
    await callback.answer("Отменяю…")
    problem = await moonraker.command(session, printer, "cancel")
    await open_printer(callback.message, printer, session, notifier,
                       f"⚠️ Не получилось: {problem}." if problem else "Команда отмены принята.")


@router.callback_query(F.data.startswith("bed:"))
async def cb_bed(callback: CallbackQuery, session, notifier):
    printer = callback.data.split(":")[1]
    await callback.answer("Смотрю на стол…")
    notifier.forget(callback.message.chat.id)
    snapshot = await moonraker.read(session, printer)
    if snapshot.busy or not snapshot.online:
        return await open_printer(callback.message, printer, session, notifier)
    title = PRINTERS[printer]["name"]
    try:
        if not MES_URL:
            raise mes.MesError("MES не подключена")
        check, work = await mes.bed_check(session, title), await mes.has_work(session, title)
    except mes.MesError as error:
        photo = await moonraker.photo(session, printer)
        text = f"📷 <b>{title}: стол сейчас</b>\nОценить и подтвердить нельзя: {escape(str(error))}."
        return await show(callback.message, text, keyboards.printer(printer, snapshot), photo)
    markup = keyboards.bed(printer, keyboards.job_number(snapshot), check["result"]) if work else keyboards.printer(printer, snapshot)
    await show(callback.message, texts.bed(title, check, work), markup, check["photo"])


@router.callback_query(F.data.startswith("bedok:") | F.data.startswith("bedno:"))
async def cb_bed_answer(callback: CallbackQuery, session):
    answer, printer, number = callback.data.split(":")
    title, clean = PRINTERS[printer]["name"], answer == "bedok"
    snapshot = await moonraker.read(session, printer)
    late = ("Нет связи с принтером. Ответ не принят." if not snapshot.online else
            "Печать уже идёт, подтверждать стол не нужно." if snapshot.busy else
            "После этого фото была другая печать. Проверьте стол ещё раз." if keyboards.job_number(snapshot) != number else "")
    if late:
        await callback.answer(late, show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=keyboards.printer(printer, snapshot))
        except TelegramBadRequest:
            pass        # кнопки уже убраны или сообщение слишком старое
        return
    try:
        await mes.answer_bed(session, title, clean)
    except mes.MesError as error:
        return await callback.answer(f"Не принято: {error}"[:200], show_alert=True)
    await callback.answer()
    text = (f"✅ <b>{title}: стол чистый</b>\nMES может ставить следующую работу." if clean else
            f"⛔️ <b>{title}: запуск запрещён</b>\nMES не начнёт печать, пока вы не подтвердите чистый стол.")
    await callback.message.edit_caption(caption=text, reply_markup=keyboards.printer(printer, snapshot)) \
        if callback.message.photo else await callback.message.edit_text(text, reply_markup=keyboards.printer(printer, snapshot))
