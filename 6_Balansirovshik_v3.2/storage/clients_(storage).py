

from __future__ import annotations

import json
from pathlib import Path

class ClientStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

        return data if isinstance(data, dict) else {}

    def name_for(self, ip_address: str, default: str) -> str:
        return self._read().get(ip_address, default)

    def set_name(self, ip_address: str, name: str) -> None:
        names = self._read()
        names[ip_address] = name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(names, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
