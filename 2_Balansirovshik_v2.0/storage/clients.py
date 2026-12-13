import json
from pathlib import Path

class ClientStore:
    def __init__(self, path="clients.json"):
        self.path = Path(path)
        self.data = self._load()

    def _load(self):
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def save(self):
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def name_for(self, ip, default=None):
        return self.data.get(ip, default or ip)

    def set_name(self, ip, name):
        self.data[ip] = name
        self.save()
