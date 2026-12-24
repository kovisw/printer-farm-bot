"""Запросы к принтерам. Команды шлём только по кнопке человека."""

import asyncio
from dataclasses import asdict, dataclass
import urllib.parse

import aiohttp

from src.config import MOONRAKER_PORT, PRINTERS

TIMEOUT = aiohttp.ClientTimeout(total=5, connect=2)
UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=180, connect=3)
OBJECTS = ("print_stats&extruder&heater_bed&display_status&virtual_sdcard=progress&webhooks"
           "&filament_switch_sensor%20e0_sensor=filament_detected")
ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError)


@dataclass
class Snapshot:
    online: bool = False
    state: str = "offline"          # printing, paused, complete, standby, cancelled, error, shutdown
    filename: str = ""
    progress: float = 0.0
    elapsed: float = 0.0            # секунды печати без пауз
    nozzle: float = 0.0
    bed: float = 0.0
    filament: bool | None = None
    message: str = ""
    job: str = ""                   # последняя запись истории: номер и время начала
    job_status: str = ""
    job_file: str = ""
    job_seconds: float = 0.0
    job_ended: float = 0.0

    @property
    def busy(self):
        return self.state in ("printing", "paused")

    @property
    def left(self):
        if 0.01 < self.progress < 1 and self.elapsed > 60:
            return self.elapsed * (1 - self.progress) / self.progress
        return None

    def dump(self):
        return asdict(self)


def base(printer_id):
    return f"http://{PRINTERS[printer_id]['ip']}:{MOONRAKER_PORT}"


async def get(session, printer_id, path):
    async with session.get(base(printer_id) + path, timeout=TIMEOUT) as response:
        response.raise_for_status()
        return (await response.json())["result"]


async def read(session, printer_id):
    try:
        status = (await get(session, printer_id, "/printer/objects/query?" + OBJECTS))["status"]
        jobs = (await get(session, printer_id, "/server/history/list?limit=1&order=desc"))["jobs"]
    except ERRORS:
        return Snapshot()
    stats, job = status.get("print_stats") or {}, jobs[0] if jobs else {}
    klipper = status.get("webhooks") or {}
    ready = klipper.get("state") == "ready"
    progress = (status.get("display_status") or {}).get("progress")
    if progress is None:
        progress = (status.get("virtual_sdcard") or {}).get("progress")
    return Snapshot(
        online=True,
        state=stats.get("state") or "standby" if ready else "error" if klipper.get("state") == "error" else "shutdown",
        filename=stats.get("filename") or "",
        progress=progress or 0.0,
        elapsed=stats.get("print_duration") or 0.0,
        nozzle=(status.get("extruder") or {}).get("temperature") or 0.0,
        bed=(status.get("heater_bed") or {}).get("temperature") or 0.0,
        filament=(status.get("filament_switch_sensor e0_sensor") or {}).get("filament_detected"),
        message=(stats.get("message") if ready else klipper.get("state_message")) or "",
        job=f"{job.get('job_id')}:{job.get('start_time')}" if job else "",
        job_status=job.get("status") or "",
        job_file=job.get("filename") or "",
        job_seconds=job.get("print_duration") or 0.0,
        job_ended=job.get("end_time") or 0.0,
    )


async def read_all(session):
    return dict(zip(PRINTERS, await asyncio.gather(*(read(session, printer_id) for printer_id in PRINTERS))))


async def command(session, printer_id, action):
    """pause, resume или cancel. Возвращает текст ошибки или None."""
    try:
        async with session.post(f"{base(printer_id)}/printer/print/{action}",
                                timeout=aiohttp.ClientTimeout(total=20, connect=3)) as response:
            return None if response.status == 200 else f"принтер ответил {response.status}"
    except asyncio.TimeoutError:
        return "принтер не подтвердил команду, проверьте его"
    except (aiohttp.ClientError, OSError):
        return "нет связи с принтером"


async def upload(session, printer_id, path, name):
    try:
        with open(path, "rb") as file:
            form = aiohttp.FormData()
            form.add_field("file", file, filename=name)
            async with session.post(base(printer_id) + "/server/files/upload", data=form, timeout=UPLOAD_TIMEOUT) as response:
                return None if response.status == 201 else f"принтер ответил {response.status}"
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return "связь оборвалась"


async def start(session, printer_id, name):
    try:
        async with session.post(f"{base(printer_id)}/printer/print/start?filename={urllib.parse.quote(name)}",
                                timeout=aiohttp.ClientTimeout(total=20, connect=3)) as response:
            return None if response.status == 200 else f"принтер ответил {response.status}"
    except asyncio.TimeoutError:
        return "принтер не подтвердил запуск, проверьте его"
    except (aiohttp.ClientError, OSError):
        return "нет связи с принтером"


async def photo(session, printer_id):
    """Свежий кадр камеры или None. Первый кадр потока бывает старым, берём второй."""
    url = f"http://{PRINTERS[printer_id]['ip']}/webcam/?action=stream"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=6, connect=2)) as response:
            if response.status != 200:
                return None
            data, seen = bytearray(), 0
            async for chunk in response.content.iter_chunked(32768):
                data.extend(chunk)
                while (start_at := data.find(b"\xff\xd8")) >= 0 and (end := data.find(b"\xff\xd9", start_at)) >= 0:
                    frame, seen = bytes(data[start_at:end + 2]), seen + 1
                    del data[:end + 2]
                    if seen == 2:
                        return frame
                if len(data) > 4_000_000:
                    return None
    except ERRORS:
        pass
    return None
