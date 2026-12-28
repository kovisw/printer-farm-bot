"""Все тексты бота. Первая строка сообщения видна в шторке телефона, поэтому главное стоит в ней."""

from datetime import datetime
from html import escape
import re

from src.config import PRINTERS, TZ

BED = {
    "clean": "🟢 <b>{name}: стол чистый</b>",
    "occupied": "🔴 <b>{name}: на столе что-то есть</b>",
    "no_plate": "🔴 <b>{name}: нет пластины</b>",
    "unclear": "🟡 <b>{name}: по фото не понять</b>",
}


def name(printer_id):
    return PRINTERS[printer_id]["name"]


def model(filename):
    """Имя файла без папки и расширения."""
    short = re.sub(r"\.(gcode|gco|g)$", "", filename.rsplit("/", 1)[-1], flags=re.I)
    short = " ".join(short.split())
    return escape(short if len(short) <= 60 else short[:57] + "…") or "без имени"


def span(seconds):
    minutes = max(0, round(seconds / 60))
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} мин"
    return f"{hours} ч {minutes} мин" if minutes else f"{hours} ч"


def clock(timestamp, now):
    moment, today = datetime.fromtimestamp(timestamp, TZ), datetime.fromtimestamp(now, TZ)
    return moment.strftime("%H:%M" if moment.date() == today.date() else "%d.%m %H:%M")


def bar(progress):
    filled = min(10, int(progress * 10 + 0.5))
    return "▰" * filled + "▱" * (10 - filled) + f" {int(progress * 100)}%"


def until(snapshot, now):
    if snapshot.left is None:
        return "время пока считается"
    return f"ещё {span(snapshot.left)}, до {clock(now + snapshot.left, now)}"


def farm(snapshots, now):
    blocks = []
    for printer_id, snapshot in snapshots.items():
        title = f"<b>{name(printer_id)}</b>"
        if not snapshot.online:
            blocks.append(f"🔌 {title} · нет связи")
        elif snapshot.state == "printing":
            blocks.append(f"🟢 {title} · {model(snapshot.filename)}\n{bar(snapshot.progress)} · {until(snapshot, now)}")
        elif snapshot.state == "paused":
            reason = "кончился пластик" if snapshot.filament is False else "пауза"
            blocks.append(f"⏸ {title} · {reason}\n{model(snapshot.filename)} · {bar(snapshot.progress)}")
        elif snapshot.state in ("error", "shutdown"):
            blocks.append(f"🔴 {title} · ошибка, нужен человек")
        elif snapshot.state == "complete":
            blocks.append(f"✅ {title} · готово, снимите деталь\n{model(snapshot.job_file)}")
        else:
            blocks.append(f"⚪️ {title} · свободен")
    active = sum(snapshot.state == "printing" for snapshot in snapshots.values())
    head = f"🏭 <b>Печатают {active} из {len(snapshots)}</b>" if active else "🏭 <b>Ферма стоит</b>"
    return "\n\n".join([head, *blocks, f"<i>Обновлено в {clock(now, now)}</i>"])


def printer(printer_id, snapshot, now):
    title = name(printer_id)
    if not snapshot.online:
        return f"🔌 <b>{title}: нет связи</b>\nПроверьте питание и сеть."
    heat = f"Сопло {snapshot.nozzle:.0f}°, стол {snapshot.bed:.0f}°"
    if snapshot.state == "printing":
        return (f"🟢 <b>{title}: {until(snapshot, now)}</b>\n{model(snapshot.filename)}\n"
                f"{bar(snapshot.progress)}\n{heat}")
    if snapshot.state == "paused":
        reason = "кончился пластик" if snapshot.filament is False else "печать на паузе"
        return f"⏸ <b>{title}: {reason}</b>\n{model(snapshot.filename)}\n{bar(snapshot.progress)}\n{heat}"
    if snapshot.state in ("error", "shutdown"):
        return f"🔴 <b>{title}: ошибка</b>\n{problem(snapshot.message)}\n{heat}"
    last = f"\nПоследняя печать: {model(snapshot.job_file)}" if snapshot.job_file else ""
    head = "готово, снимите деталь" if snapshot.state == "complete" else "свободен"
    return f"{'✅' if snapshot.state == 'complete' else '⚪️'} <b>{title}: {head}</b>{last}\n{heat}"


def problem(message):
    first = next((line.strip() for line in message.splitlines() if line.strip()), "")
    return f"Принтер пишет: <code>{escape(first[:200])}</code>" if first else "Причину принтер не назвал."


def event(item, now):
    """Уведомление. Порядок строк: что случилось и что делать, какая печать, подробности."""
    title, file = name(item.printer), model(item.filename) if item.filename else ""
    if item.kind == "done":
        return f"✅ <b>{title}: готово, снимите деталь</b>\n{file}\n\nПечатал {span(item.seconds)}, закончил в {clock(item.when, now)}"
    if item.kind == "feed":
        return (f"🆘 <b>{title}: пластик не идёт</b>\nПохоже на пробку или обрыв. Печать продолжается впустую, "
                f"посмотрите на фото и на принтер.\n\n{escape(item.detail)}")
    if item.kind == "error":
        return f"🔴 <b>{title}: печать сорвалась</b>\n{file}\n\n{problem(item.detail)}"
    if item.kind == "fault":
        return f"🔴 <b>{title}: ошибка принтера</b>\n{problem(item.detail)}"
    if item.kind == "cancelled":
        return f"🛑 <b>{title}: печать отменена</b>\n{file}\n\nПечатал {span(item.seconds)}. Стол надо очистить."
    if item.kind == "no_filament":
        return f"🧵 <b>{title}: кончился пластик</b>\nПоставьте катушку и продолжите печать.\n\n{file}"
    if item.kind == "paused":
        return f"⏸ <b>{title}: печать на паузе</b>\n{file}"
    if item.kind == "offline":
        tail = f"\nПечатал: {file}. Сам принтер может продолжать." if file else ""
        return f"🔌 <b>{title}: нет связи</b>{tail}\n\nПропал в {clock(item.when, now)}"
    if item.kind == "online":
        return f"🔗 <b>{title}: снова на связи</b>\nНе было {span(item.seconds)}"
    raise ValueError(item.kind)


def bed(title, check, work=True):
    text = BED[check["result"]].format(name=title)
    if not work:
        return f"{text}\nОчередь MES пуста, подтверждать нечего.\n\nКамера: {escape(check['detail'])}"
    if check["result"] == "clean":
        return text + "\nПодтвердите, если согласны с фото."
    advice = {"occupied": "Уберите всё и проверьте ещё раз.", "no_plate": "Верните пластину и проверьте ещё раз.",
              "unclear": "Решите сами по фото."}[check["result"]]
    return f"{text}\n{advice}\n\nКамера: {escape(check['detail'])}"
