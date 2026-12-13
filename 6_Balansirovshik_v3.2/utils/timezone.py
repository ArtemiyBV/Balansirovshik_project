from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")

def moscow_time(timestamp: float | None = None) -> str:
    instant = datetime.now(timezone.utc) if timestamp is None else datetime.fromtimestamp(
        float(timestamp), timezone.utc
    )
    return instant.astimezone(MOSCOW).strftime("%Y-%m-%d %H:%M:%S")
