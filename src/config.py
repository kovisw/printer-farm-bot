import os
from datetime import timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("USER_ID") or 0)
# кого пустить сразу, без запроса владельцу: ID через запятую
ALLOWED_USERS = [int(value) for value in os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",") if value]
TG_PROXY = os.getenv("TG_PROXY", "")
# адрес MES внутри сети Docker. Пусто: проверки стола и сигнала о подаче пластика не будет
MES_URL = os.getenv("MES_URL", "").rstrip("/")
DATA_DIR = Path(os.getenv("DATA_DIR", "data"))

MOONRAKER_PORT = 7125
POLL_SECONDS = 15
OFFLINE_SECONDS = 180   # короткие обрывы связи не беспокоят
TZ = timezone(timedelta(hours=3))

PRINTERS = {
    str(n): {
        "name": f"PRN-0{n}",
        "ip": f"192.168.10.10{n}",
        "fluidd": os.getenv(f"WEBAPP_URL_{n}", ""),
    }
    for n in (1, 2, 3)
}
