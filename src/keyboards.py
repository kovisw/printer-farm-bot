from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from src.config import PRINTERS


def button(text, data, style=None):
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def rows(*lines):
    return InlineKeyboardMarkup(inline_keyboard=[line for line in lines if line])


def farm(snapshots, owner):
    icons = {"printing": "🟢", "paused": "⏸", "offline": "🔌", "error": "🔴", "shutdown": "🔴", "complete": "✅"}
    return rows(
        [button(f"{icons.get(s.state, '⚪️')} {PRINTERS[p]['name']}", f"p:{p}") for p, s in snapshots.items()],
        [button("🔄 Обновить", "farm"), button("🔔 Уведомления", "set")],
        [button("👥 Доступ", "people")] if owner else None,
    )


def job_number(snapshot):
    return snapshot.job.split(":")[0]


def printer(printer_id, snapshot):
    control, bed = None, None
    if snapshot.state == "printing":
        control = [button("⏸ Пауза", f"pause:{printer_id}"),
                   button("🛑 Отменить", f"stop:{printer_id}:{job_number(snapshot)}", "danger")]
    elif snapshot.state == "paused":
        control = [button("▶️ Продолжить", f"resume:{printer_id}", "success"),
                   button("🛑 Отменить", f"stop:{printer_id}:{job_number(snapshot)}", "danger")]
    elif snapshot.online:
        bed = [button("🧹 Проверить стол", f"bed:{printer_id}")]
    links = [button("🔄 Обновить", f"p:{printer_id}")]
    if PRINTERS[printer_id]["fluidd"]:
        links.append(InlineKeyboardButton(text="🌐 Fluidd", web_app=WebAppInfo(url=PRINTERS[printer_id]["fluidd"])))
    return rows(control, bed, links, [button("← Вся ферма", "farm")])


def confirm_stop(printer_id, number):
    return rows([button("Да, отменить печать", f"stopyes:{printer_id}:{number}", "danger")],
                [button("Нет, пусть печатает", f"p:{printer_id}")])


def event(item):
    title = PRINTERS[item.printer]["name"]
    if item.kind in ("done", "cancelled", "error"):
        return rows([button("🧹 Проверить стол", f"bed:{item.printer}")], [button(f"Открыть {title}", f"p:{item.printer}")])
    if item.kind == "feed":
        return rows([button("⏸ Поставить на паузу", f"pause:{item.printer}", "danger")],
                    [button("📷 Новое фото и отмена", f"p:{item.printer}")])
    return rows([button(f"Открыть {title}", f"p:{item.printer}")])


def bed(printer_id, number, result):
    again = [button("🔄 Проверить ещё раз", f"bed:{printer_id}")]
    refuse = [button("⛔️ Отказать", f"bedno:{printer_id}:{number}", "danger")]
    if result in ("clean", "unclear"):
        return rows([button("✅ Стол чистый", f"bedok:{printer_id}:{number}", "success"), *refuse], again)
    return rows(refuse, again)


def settings(user):
    levels = (("all", "Все"), ("important", "Только важные"), ("off", "Выключить"))
    return rows(
        *[[button(("● " if user["notify"] == key else "○ ") + text, f"set:{key}")] for key, text in levels],
        [button("🌙 Ночью без звука: " + ("да" if user["quiet_night"] else "нет"), "set:night")],
        [button("← Вся ферма", "farm")],
    )


def request(user_id):
    return rows([button("✅ Пустить", f"allow:{user_id}", "success"), button("⛔️ Отказать", f"deny:{user_id}", "danger")])


def people(storage):
    lines = [[button(f"Убрать {entry['name'] or user_id}", f"drop:{user_id}")]
             for user_id, entry in storage.users.items() if user_id != str(storage.owner)]
    waiting = [[button(f"Пустить {entry['name'] or user_id}", f"allow:{user_id}", "success")]
               for user_id, entry in storage.data["requests"].items()]
    return rows(*waiting[:20], *lines, [button("← Вся ферма", "farm")])


def choose_printer(token):
    return rows([button(entry["name"], f"to:{token}:{printer_id}") for printer_id, entry in PRINTERS.items()],
                [button("Не загружать", f"forget:{token}")])


def choose_action(token, printer_id):
    return rows([button("🚀 Загрузить и печатать", f"print:{token}:{printer_id}", "primary")],
                [button("📤 Только загрузить", f"load:{token}:{printer_id}")],
                [button("Не загружать", f"forget:{token}")])


def launch(token, printer_id, allowed):
    return rows([button("🚀 Стол чистый, запустить", f"go:{token}:{printer_id}", "success")] if allowed
                else [button("🔄 Проверить ещё раз", f"look:{token}:{printer_id}")],
                [button("Не запускать", f"forget:{token}")])
