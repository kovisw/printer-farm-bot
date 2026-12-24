from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from src import keyboards
from src.handlers.common import show

router = Router()

SETTINGS = ("🔔 <b>Что присылать</b>\n\n<b>Все</b>: готово, пауза, отмена, связь и всё важное.\n"
            "<b>Только важные</b>: пластик не идёт или кончился, печать сорвалась, принтер пропал во время печати.\n\n"
            "Важное приходит со звуком и ночью. Ночь: с 23:00 до 8:00.")


@router.message(Command("settings"))
async def cmd_settings(message: Message, store):
    await message.answer(SETTINGS, reply_markup=keyboards.settings(store.user(message.from_user.id)))


@router.callback_query(F.data == "set")
@router.callback_query(F.data.startswith("set:"))
async def cb_settings(callback: CallbackQuery, store, notifier):
    notifier.forget(callback.message.chat.id)
    value, user = callback.data.partition(":")[2], store.user(callback.from_user.id)
    if value == "night":
        store.set(callback.from_user.id, quiet_night=not user["quiet_night"])
    elif value in ("all", "important", "off"):
        store.set(callback.from_user.id, notify=value)
    await callback.answer("Сохранено" if value else None)
    await show(callback.message, SETTINGS, keyboards.settings(store.user(callback.from_user.id)))


def people_text(store):
    lines = [f"• {escape(entry['name']) or user_id}" + (" (владелец)" if user_id == str(store.owner) else "")
             for user_id, entry in store.users.items()]
    waiting = {"waiting": "ждёт ответа", "denied": "отказано"}
    asked = [f"• {escape(entry['name']) or user_id}, {waiting[entry['state']]}"
             for user_id, entry in store.data["requests"].items()]
    return "👥 <b>Кто пользуется ботом</b>\n" + "\n".join(lines) + ("\n\n<b>Просили доступ</b>\n" + "\n".join(asked) if asked else "")


@router.callback_query(F.data == "people")
@router.callback_query(F.data.startswith("allow:") | F.data.startswith("deny:") | F.data.startswith("drop:"))
async def cb_people(callback: CallbackQuery, store, notifier):
    if callback.from_user.id != store.owner:
        return await callback.answer("Список ведёт владелец.", show_alert=True)
    notifier.forget(callback.message.chat.id)
    action, _, user_id = callback.data.partition(":")
    if action == "allow":
        store.allow(user_id)
        try:
            await callback.bot.send_message(int(user_id), "✅ <b>Вас пустили</b>\nОткрыть ферму: /farm")
        except TelegramAPIError:
            pass
    elif action in ("deny", "drop"):
        store.deny(user_id)
        notifier.forget(int(user_id))
    await callback.answer({"allow": "Доступ открыт", "deny": "Отказано", "drop": "Убран из списка"}.get(action))
    await show(callback.message, people_text(store), keyboards.people(store))
