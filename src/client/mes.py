"""MES: проверка стола, подтверждение и сигнал, что пластик не подаётся."""

import asyncio
from base64 import b64decode

import aiohttp

from src.config import MES_URL

TIMEOUT = aiohttp.ClientTimeout(total=25, connect=3)
FAILURES = (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError)


class MesError(Exception):
    """Текст для человека."""


async def call(session, method, path):
    try:
        async with session.request(method, MES_URL + path, timeout=TIMEOUT) as response:
            body = await response.json(content_type=None)
            if response.status == 200:
                return body
            detail = body.get("detail") if isinstance(body, dict) else None
            if response.status == 404:
                raise MesError("эта версия MES так не умеет" if detail == "Not Found" else detail or "MES не нашла принтер")
            raise MesError(detail if isinstance(detail, str) else f"MES ответила {response.status}")
    except FAILURES as error:
        raise MesError("нет связи с MES") from error


async def bed_check(session, name):
    result = await call(session, "GET", f"/api/printers/{name}/bed-check")
    result["photo"] = b64decode(result["photo"]) if result.get("photo") else None
    return result


async def answer_bed(session, name, clean):
    await call(session, "POST", f"/api/printers/{name}/{'bed-cleared' if clean else 'bed-refused'}")


async def dispatch_states(session):
    """Готовность принтеров к следующей работе по версии MES."""
    printers = (await call(session, "GET", "/api/printers"))["printers"]
    return {printer["id"]: (printer.get("dispatch") or {}).get("state") for printer in printers}


async def has_work(session, name):
    """Есть ли в очереди работа, которую MES может начать на этом принтере. Без неё подтверждать стол незачем."""
    jobs = (await call(session, "GET", "/api/queue"))["jobs"]
    return any(job["state"] == "queued" and job["preferred_printer"] in (None, name)
               or job["state"] in ("staging", "staged") and job["printer"] == name for job in jobs)


async def feed_alerts(session):
    return (await call(session, "GET", "/api/logs?category=print&q=feed_lost&limit=20"))["events"]
