"""Бот целиком на поддельном Telegram и поддельных принтерах."""

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.types import CallbackQuery, Chat, Document, Message, PhotoSize, Update, User

from bot import build
from src import texts
from src.client import mes, moonraker
from src.client.moonraker import Snapshot
from src.handlers import farm, people, upload
from src.services.monitor import Event, Monitor, sound, step
from src.storage import Storage

OWNER, FRIEND, STRANGER = 10, 20, 30
NOW = 1798150000.0
PRINTING = Snapshot(True, "printing", "папка/Козочка.gcode", 0.62, 6 * 3600, 255, 70, True, "", "0002A8:1", "in_progress", "Козочка.gcode")
IDLE = Snapshot(True, "standby", "", 0, 0, 30, 25, True, "", "0002A8:1", "completed", "Козочка.gcode", 23400, NOW)


class Telegram(BaseSession):
    """Запоминает вызовы Bot API и отвечает как настоящий."""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name in ("SendMessage", "SendPhoto", "EditMessageText", "EditMessageMedia", "EditMessageCaption"):
            photo = name in ("SendPhoto", "EditMessageMedia")
            return Message(message_id=len(self.calls) + 100, date=datetime.now(timezone.utc),
                           chat=Chat(id=method.chat_id, type="private"),
                           photo=[PhotoSize(file_id="uploaded", file_unique_id="u", width=1, height=1)] if photo else None)
        return True

    def names(self):
        return [type(call).__name__ for call in self.calls]

    def text(self):
        call = next(c for c in reversed(self.calls) if type(c).__name__ != "AnswerCallbackQuery" and type(c).__name__ != "DeleteMessage")
        media = getattr(call, "media", None)
        return media.caption if media else getattr(call, "text", None) or getattr(call, "caption", None)

    def buttons(self):
        call = next(c for c in reversed(self.calls) if getattr(c, "reply_markup", None))
        return [b.callback_data for row in call.reply_markup.inline_keyboard for b in row]


class BotTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "data" / "bot.json"
        self.storage = Storage(self.path, OWNER, [FRIEND])
        self.telegram = Telegram()
        self.bot = Bot("1:test", session=self.telegram, default=DefaultBotProperties(parse_mode="HTML"))
        for module in (farm, people, upload):
            module.router._parent_router = None
        self.dispatcher, self.notifier = build(self.bot, None, self.storage)
        self.snapshot = PRINTING
        self.addCleanup(patch.stopall)
        patch.object(moonraker, "read", AsyncMock(side_effect=lambda session, printer: replace(self.snapshot))).start()
        patch.object(moonraker, "read_all", AsyncMock(side_effect=lambda session: {p: replace(self.snapshot) for p in "123"})).start()
        patch.object(moonraker, "photo", AsyncMock(return_value=b"jpeg")).start()
        self.command = patch.object(moonraker, "command", AsyncMock(return_value=None)).start()
        self.start = patch.object(moonraker, "start", AsyncMock(return_value=None)).start()
        self.updates = 0
        upload.files.clear()

    def message(self, user, chat="private", **content):
        return Message(message_id=5, date=datetime.now(timezone.utc), chat=Chat(id=user, type=chat),
                       from_user=User(id=user, is_bot=False, first_name=f"<User {user}>"), **content)

    async def feed(self, **update):
        self.updates += 1
        await self.dispatcher.feed_update(self.bot, Update(update_id=self.updates, **update))

    async def write(self, user, text="/start", **content):
        await self.feed(message=self.message(user, text=text, **content))

    async def press(self, user, data, photo=False):
        kept = {"photo": [PhotoSize(file_id="x", file_unique_id="x", width=1, height=1)]} if photo else {"text": "old"}
        await self.feed(callback_query=CallbackQuery(id="1", from_user=User(id=user, is_bot=False, first_name="U"),
                                                     chat_instance="1", data=data, message=self.message(user, **kept)))

    # --- доступ

    async def test_stranger_gets_nothing_until_the_owner_allows(self):
        await self.write(STRANGER)
        request = self.telegram.calls[-1]
        self.assertEqual(request.chat_id, OWNER)
        self.assertIn("&lt;User 30&gt; просит доступ", request.text)
        self.assertEqual(self.telegram.buttons(), [f"allow:{STRANGER}", f"deny:{STRANGER}"])
        count = len(self.telegram.calls)
        await self.write(STRANGER, "пустите")
        self.assertEqual(len(self.telegram.calls), count)
        await self.press(STRANGER, "stopyes:2:0002A8")
        self.command.assert_not_awaited()
        await self.press(OWNER, f"allow:{STRANGER}")
        await self.write(STRANGER)
        self.assertIn("Печатают 3 из 3", self.telegram.text())
        self.assertIn(str(STRANGER), Storage(self.path, OWNER).users)

    async def test_only_the_owner_manages_the_list(self):
        await self.press(FRIEND, f"allow:{STRANGER}")
        await self.press(FRIEND, f"drop:{OWNER}")
        self.assertIsNone(self.storage.user(STRANGER))
        await self.press(OWNER, f"drop:{FRIEND}")
        self.assertIsNone(self.storage.user(FRIEND))
        await self.press(OWNER, f"drop:{OWNER}")
        self.assertIsNotNone(self.storage.user(OWNER))

    async def test_groups_are_ignored(self):
        await self.feed(message=self.message(OWNER, chat="group", text="/start"))
        self.assertEqual(self.telegram.calls, [])

    # --- управление

    async def test_cancel_needs_a_second_press_for_the_same_print(self):
        await self.press(OWNER, "stop:2:0002A8")
        self.command.assert_not_awaited()
        self.assertIn("Отменить печать на PRN-02?", self.telegram.text())
        await self.press(OWNER, "stopyes:2:000001", photo=True)
        self.command.assert_not_awaited()
        await self.press(OWNER, "stopyes:2:0002A8", photo=True)
        self.command.assert_awaited_once_with(None, "2", "cancel")

    async def test_failed_command_is_reported(self):
        self.command.return_value = "нет связи с принтером"
        await self.press(OWNER, "pause:1")
        self.assertIn("Не получилось: нет связи", self.telegram.text())

    async def test_farm_screen_updates_itself(self):
        await self.write(OWNER, "/farm")
        await self.notifier.refresh({"1": IDLE, "2": PRINTING, "3": IDLE}, NOW)
        self.assertEqual(self.telegram.names()[-1], "EditMessageText")
        self.assertIn("Печатают 1 из 3", self.telegram.text())

    async def test_part_stays_on_the_bed_until_the_screen_is_confirmed(self):
        self.snapshot = Snapshot(True, "standby", job="1:1", job_status="completed", job_file="a.gcode")
        self.storage.data["beds"] = {"PRN-02": "waiting", "PRN-01": "confirmed"}
        await self.write(OWNER, "/farm")
        self.assertEqual(self.telegram.text().count("снимите деталь"), 1)

    async def test_buttons_of_the_previous_bot_do_nothing_and_say_so(self):
        for data in ("cancel_2", "pause_1", "status_all", "main_menu"):
            await self.press(OWNER, data)
            self.assertIn("прежней версии", self.telegram.calls[-1].text)
        self.command.assert_not_awaited()

    # --- стол

    async def check(self, result, press="bed:2"):
        self.snapshot = IDLE
        answer = {"result": result, "detail": "причина", "photo": b"bed"}
        with patch.object(farm, "MES_URL", "http://mes"), patch.object(mes, "bed_check", AsyncMock(return_value=answer)):
            await self.press(OWNER, press)

    async def test_doubtful_bed_can_be_confirmed_and_a_bad_one_cannot(self):
        for result, allowed in (("clean", True), ("unclear", True), ("occupied", False), ("no_plate", False)):
            await self.check(result)
            self.assertEqual("bedok:2:0002A8" in self.telegram.buttons(), allowed, result)
            self.assertIn("bedno:2:0002A8", self.telegram.buttons())

    async def test_answer_goes_to_the_mes_only_for_the_photographed_print(self):
        self.snapshot = IDLE
        with patch.object(mes, "answer_bed", AsyncMock()) as answer:
            await self.press(OWNER, "bedok:2:OLD", photo=True)
            answer.assert_not_awaited()
            await self.press(OWNER, "bedok:2:0002A8", photo=True)
            answer.assert_awaited_once_with(None, "PRN-02", True)
            answer.side_effect = mes.MesError("Нажмите «ОК» на экране принтера.")
            await self.press(OWNER, "bedno:2:0002A8", photo=True)
        self.assertIn("Нажмите «ОК»", self.telegram.calls[-1].text)

    # --- файлы

    async def send_file(self, name="Козочка.gcode"):
        await self.feed(message=self.message(OWNER, document=Document(file_id="f", file_unique_id="f", file_name=name, file_size=10)))
        return next(iter(upload.files), None)

    async def test_file_starts_only_after_a_look_at_the_bed_and_only_once(self):
        self.snapshot = IDLE
        token = await self.send_file()
        with patch.object(Bot, "download", AsyncMock()), patch.object(moonraker, "upload", AsyncMock(return_value=None)):
            await self.press(OWNER, f"print:{token}:2")
        self.start.assert_not_awaited()
        self.assertIn("стол чистый?", self.telegram.text())
        await self.press(FRIEND, f"go:{token}:2", photo=True)
        await self.press(OWNER, f"go:{token}:1", photo=True)
        self.start.assert_not_awaited()
        await self.press(OWNER, f"go:{token}:2", photo=True)
        await self.press(OWNER, f"go:{token}:2", photo=True)
        self.start.assert_awaited_once_with(None, "2", "Козочка.gcode")

    async def test_file_is_refused_by_a_busy_printer_and_by_type(self):
        token = await self.send_file("../bad<name>.gcode")
        self.assertEqual(upload.files[token]["name"], "_bad_name_.gcode")
        await self.press(OWNER, f"print:{token}:2")
        self.assertIn("сейчас печатает", self.telegram.calls[-1].text)
        upload.files.clear()
        self.assertIsNone(await self.send_file("photo.png"))

    # --- уведомления

    async def test_notification_starts_with_the_main_thing_and_uploads_the_photo_once(self):
        self.storage.set(FRIEND, notify="important")
        await self.notifier.event(Event("done", "2", "Козочка.gcode", 23400, NOW), NOW)
        self.assertEqual([call.chat_id for call in self.telegram.calls], [OWNER])
        self.assertTrue(self.telegram.text().startswith("✅ <b>PRN-02: готово, снимите деталь</b>\nКозочка"))
        self.telegram.calls.clear()
        await self.notifier.event(Event("feed", "2", detail="44% вместо 55%"), NOW)
        self.assertEqual({call.chat_id for call in self.telegram.calls}, {OWNER, FRIEND})
        self.assertEqual(self.telegram.calls[1].photo, "uploaded")
        self.assertIn("pause:2", self.telegram.buttons())

    async def test_mes_events_are_told_once_and_old_ones_never(self):
        monitor = Monitor(None, self.storage, self.notifier)
        alert = {"id": 7, "printer": "PRN-02", "detail": "44%"}
        with patch.object(mes, "feed_alerts", AsyncMock(return_value=[alert])) as alerts, \
                patch.object(mes, "dispatch_states", AsyncMock(return_value={"PRN-02": "waiting_confirmation"})) as states, \
                patch.object(mes, "bed_check", AsyncMock(return_value={"result": "no_plate", "detail": "снята", "photo": b"x"})):
            await monitor.poll_mes(NOW)
            self.assertEqual(self.telegram.calls, [])
            alerts.return_value = [alert, {**alert, "id": 8}]
            states.return_value = {"PRN-02": "cooldown"}
            for _ in range(3):
                await monitor.poll_mes(NOW)
        said = [call.caption for call in self.telegram.calls if call.chat_id == OWNER]
        self.assertEqual(len(said), 2)
        self.assertIn("пластик не идёт", said[0])
        self.assertIn("нет пластины", said[1])


class StepTest(unittest.TestCase):
    def run_steps(self, *snapshots, gap=15):
        state, kinds, now = None, [], NOW
        for snapshot in snapshots:
            state, events = step("2", state, snapshot, now)
            state = json.loads(json.dumps(state))
            kinds += [event.kind for event in events]
            now += gap
        return kinds

    def test_finish_is_seen_even_if_the_printer_is_already_idle(self):
        self.assertEqual(self.run_steps(PRINTING, PRINTING, IDLE, IDLE), ["done"])

    def test_first_meeting_and_restart_do_not_retell_the_past(self):
        self.assertEqual(self.run_steps(IDLE, IDLE), [])
        self.assertEqual(self.run_steps(Snapshot(), IDLE, IDLE), [])

    def test_print_that_started_and_ended_between_polls(self):
        self.assertEqual(self.run_steps(IDLE, Snapshot(True, "standby", job="0002A9:2", job_status="completed", job_ended=NOW)), ["done"])

    def test_failure_is_one_message(self):
        broken = Snapshot(True, "shutdown", message="MCU shutdown", job="0002A8:1", job_status="klippy_shutdown", job_ended=NOW)
        self.assertEqual(self.run_steps(PRINTING, broken, broken), ["error"])
        self.assertEqual(self.run_steps(IDLE, Snapshot(True, "error", message="x", job="0002A8:1", job_status="completed", job_ended=NOW)), ["fault"])

    def test_cancel_pause_and_missing_filament(self):
        cancelled = Snapshot(True, "cancelled", job="0002A8:1", job_status="cancelled", job_ended=NOW)
        self.assertEqual(self.run_steps(PRINTING, cancelled, cancelled), ["cancelled"])
        paused = Snapshot(True, "paused", "a.gcode", filament=True, job="0002A8:1", job_status="in_progress")
        empty = Snapshot(True, "paused", "a.gcode", filament=False, job="0002A8:1", job_status="in_progress")
        self.assertEqual(self.run_steps(PRINTING, paused, paused, PRINTING, empty), ["paused", "no_filament"])

    def test_short_loss_of_link_is_silent_and_a_long_one_is_told_once(self):
        lost = Snapshot()
        self.assertEqual(self.run_steps(PRINTING, lost, lost, PRINTING), [])
        self.assertEqual(self.run_steps(PRINTING, *[lost] * 20, PRINTING), ["offline", "online"])

    def test_night_and_levels(self):
        night, day = NOW - NOW % 86400 + 23 * 3600, NOW - NOW % 86400 + 9 * 3600     # 02:00 и 12:00 по Москве
        done, feed = Event("done", "1"), Event("feed", "1")
        user = {"notify": "all", "quiet_night": True}
        self.assertEqual([sound(user, done, day), sound(user, done, night), sound(user, feed, night)], [True, False, True])
        self.assertIsNone(sound({**user, "notify": "important"}, done, day))
        self.assertIsNone(sound({**user, "notify": "off"}, feed, day))
        self.assertTrue(Event("offline", "1", was_busy=True).important)


class TextTest(unittest.TestCase):
    def test_every_event_has_a_text_and_file_names_are_escaped(self):
        for kind in ("done", "feed", "error", "fault", "cancelled", "no_filament", "paused", "offline", "online"):
            text = texts.event(Event(kind, "1", "<b>x.gcode", 60, NOW, "<i>detail"), NOW)
            self.assertIn("PRN-01", text.split("\n")[0])
            self.assertNotIn("<b>x", text)
            self.assertNotIn("<i>detail", text)

    def test_time_and_progress(self):
        self.assertEqual(texts.span(3 * 3600 + 60), "3 ч 1 мин")
        self.assertEqual(texts.bar(0.62), "▰▰▰▰▰▰▱▱▱▱ 62%")
        self.assertIn("ещё 3 ч 41 мин", texts.until(PRINTING, NOW))
        self.assertLess(len(texts.model("я" * 300 + ".gcode")), 61)


class StorageTest(unittest.TestCase):
    def test_damaged_file_stops_the_start_instead_of_losing_people(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bot.json"
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError):
                Storage(path, OWNER)
            self.assertEqual(path.read_text(encoding="utf-8"), "{")


if __name__ == "__main__":
    unittest.main()
