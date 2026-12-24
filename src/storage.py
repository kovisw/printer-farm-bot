"""Люди, настройки и последнее состояние принтеров. Переживает перезапуск контейнера."""

import json
import logging

logger = logging.getLogger(__name__)

NEW_USER = {"name": "", "notify": "all", "quiet_night": False}


class Storage:
    def __init__(self, path, owner, allowed=()):
        self.path = path
        self.owner = owner
        self.data = {"users": {}, "requests": {}, "printers": {}, "mes_event": None, "beds": {}}
        if path.exists():
            # испорченный файл не затираем: без него бот пустил бы только владельца и потерял список
            self.data.update(json.loads(path.read_text(encoding="utf-8")))
        for user_id in (owner, *allowed):
            self.data["users"].setdefault(str(user_id), dict(NEW_USER))
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.path)

    @property
    def users(self):
        return self.data["users"]

    def user(self, user_id):
        return self.users.get(str(user_id))

    def set(self, user_id, **values):
        self.users[str(user_id)].update(values)
        self.save()

    def request(self, user_id, name):
        """Запомнить просьбу о доступе. False, если о ней уже знают или в ней отказано."""
        requests = self.data["requests"]
        waiting = sum(entry["state"] == "waiting" for entry in requests.values())
        if str(user_id) in requests or waiting >= 20:
            return False
        requests[str(user_id)] = {"name": name, "state": "waiting"}
        self.save()
        return True

    def allow(self, user_id):
        entry = self.data["requests"].pop(str(user_id), {})
        self.users.setdefault(str(user_id), {**NEW_USER, "name": entry.get("name", "")})
        self.save()

    def deny(self, user_id):
        user_id = str(user_id)
        if user_id == str(self.owner):
            return
        name = (self.users.pop(user_id, None) or self.data["requests"].get(user_id) or {}).get("name", "")
        self.data["requests"][user_id] = {"name": name, "state": "denied"}
        self.save()
