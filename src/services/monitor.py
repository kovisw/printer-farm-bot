"""Следит за принтерами и решает, о чём написать.

Окончание печати берём из истории Moonraker, а не из смены состояния: так ничего не теряется,
если бот перезапустили или печать кончилась между опросами.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime
import logging
import time

from src.client import mes, moonraker
from src.config import MES_URL, OFFLINE_SECONDS, POLL_SECONDS, PRINTERS, TZ

logger = logging.getLogger(__name__)

IMPORTANT = {"feed", "error", "fault", "no_filament"}
BROKEN = ("error", "shutdown")
REASONS = {
    "klippy_shutdown": "Klipper остановился во время печати",
    "klippy_disconnect": "пропала связь с Klipper во время печати",
    "interrupted": "принтер выключился или перезагрузился во время печати",
}
OLD = 12 * 3600     # о печати, которая кончилась раньше, писать уже поздно


@dataclass
class Event:
    kind: str
    printer: str
    filename: str = ""
    seconds: float = 0.0
    when: float = 0.0
    detail: str = ""
    was_busy: bool = False

    @property
    def important(self):
        return self.kind in IMPORTANT or self.kind == "offline" and self.was_busy


def step(printer, before, snapshot, now):
    """Сравнить прошлое состояние с новым. Возвращает (что запомнить, список событий)."""
    if before is None:
        before = {"job": "", "job_status": "", "phase": "", "file": "", "lost": None, "told": False}
    after, events = dict(before), []
    if not snapshot.online:
        after["lost"] = before["lost"] or now
        if now - after["lost"] >= OFFLINE_SECONDS and not before["told"]:
            after["told"] = True
            busy = before["phase"] in ("printing", "paused")
            events.append(Event("offline", printer, before["file"] if busy else "", when=after["lost"], was_busy=busy))
        return after, events
    if before["told"]:
        events.append(Event("online", printer, seconds=now - before["lost"]))
    after.update(lost=None, told=False, job=snapshot.job, job_status=snapshot.job_status,
                 phase=snapshot.state, file=snapshot.filename)

    if not before["phase"]:
        return after, events        # первая встреча с принтером: прошлое не пересказываем
    ended = snapshot.job and snapshot.job_status not in ("", "in_progress")
    if ended and (before["job"] != snapshot.job or before["job_status"] == "in_progress"):
        if now - (snapshot.job_ended or now) < OLD:
            kind = {"completed": "done", "cancelled": "cancelled"}.get(snapshot.job_status, "error")
            detail = snapshot.message or REASONS.get(snapshot.job_status, "") if kind == "error" else ""
            events.append(Event(kind, printer, snapshot.job_file, snapshot.job_seconds, snapshot.job_ended or now, detail))
    if snapshot.state in BROKEN and before["phase"] not in BROKEN and not any(e.kind == "error" for e in events):
        events.append(Event("fault", printer, detail=snapshot.message))
    if snapshot.state == "paused" and before["phase"] != "paused":
        events.append(Event("no_filament" if snapshot.filament is False else "paused", printer, snapshot.filename))
    return after, events


def sound(user, event, now):
    """None: не писать. Иначе можно ли со звуком."""
    if user["notify"] == "off" or user["notify"] == "important" and not event.important:
        return None
    hour = datetime.fromtimestamp(now, TZ).hour
    night = user["quiet_night"] and (hour >= 23 or hour < 8)
    return event.important or not night and event.kind not in ("online", "cancelled")


class Monitor:
    def __init__(self, session, storage, notifier):
        self.session = session
        self.storage = storage
        self.notifier = notifier
        self.snapshots = {}
        self.mes_failed = False

    async def run(self):
        while True:
            try:
                await self.poll()
            except Exception:
                logger.exception("Опрос фермы")
            await asyncio.sleep(POLL_SECONDS)

    async def poll(self):
        self.snapshots = await moonraker.read_all(self.session)
        now, memory = time.time(), self.storage.data["printers"]
        for printer, snapshot in self.snapshots.items():
            state, events = step(printer, memory.get(printer), snapshot, now)
            if state != memory.get(printer):
                memory[printer] = state
                self.storage.save()     # сначала запомнить, чтобы сбой отправки не повторял сообщение вечно
            for event in events:
                await self.notifier.event(event, now)
        await self.notifier.refresh(self.notifier.refine(self.snapshots), now)
        if MES_URL:
            await self.poll_mes(now)

    async def poll_mes(self, now):
        try:
            alerts = await mes.feed_alerts(self.session)
            states = await mes.dispatch_states(self.session)
        except mes.MesError as error:
            if not self.mes_failed:
                logger.warning("MES: %s", error)
            self.mes_failed = True
            return
        self.mes_failed = False
        by_name = {entry["name"]: printer for printer, entry in PRINTERS.items()}
        seen = self.storage.data["mes_event"]
        newest = max([alert["id"] for alert in alerts], default=seen or 0)
        if newest != seen:
            self.storage.data["mes_event"] = newest
            self.storage.save()
        for alert in sorted(alerts, key=lambda alert: alert["id"]):
            if seen is not None and alert["id"] > seen and alert["printer"] in by_name:
                await self.notifier.event(Event("feed", by_name[alert["printer"]], detail=alert["detail"]), now)
        beds = self.storage.data["beds"]
        for title, state in states.items():
            # после «ОК» на экране принтера MES начинает отсчёт перед следующей работой
            stage = "confirmed" if state in ("cooldown", "quiet") else "waiting" if state == "waiting_confirmation" else "other"
            before = beds.get(title)
            if title in by_name and before != stage:
                beds[title] = stage
                self.storage.save()
                if before and stage == "confirmed":
                    await self.notifier.bed(by_name[title])
