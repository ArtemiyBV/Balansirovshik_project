

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass

from analyzer.metrics import ping_host
from analyzer.scoring import calculate_score

INTERFACE_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")

@dataclass
class ProviderState:
    name: str
    interface: str
    gateway: str
    table: int
    online: bool
    metrics: dict
    scores: dict
    status: str = "ONLINE"
    error: str | None = None

class ProviderManager:
    def __init__(self, wans: list[dict], scoring: dict) -> None:
        self.wans = wans
        self.scoring = scoring

    def _interface_problem(self, interface: str) -> tuple[str | None, str | None]:
        if not INTERFACE_PATTERN.fullmatch(str(interface)):
            return "ERROR", "Некорректное имя сетевого интерфейса"
        if not shutil.which("ip"):
            return "ERROR", "Не найдена команда ip"

        try:
            link = subprocess.run(
                ["ip", "-o", "link", "show", "dev", str(interface)],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if link.returncode:
                return "OFFLINE", f"Интерфейс {interface} не найден"
            if "LOWER_UP" not in link.stdout:
                return (
                    "OFFLINE",
                    f"Интерфейс {interface} не имеет физического линка "
                    "(LOWER_UP отсутствует)",
                )

            addresses = subprocess.run(
                ["ip", "-o", "-4", "addr", "show", "dev", str(interface)],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if (
                addresses.returncode
                or not re.search(r"inet\s+\d+\.\d+\.\d+\.\d+/", addresses.stdout)
            ):
                return "ERROR", f"На интерфейсе {interface} нет IPv4-адреса"
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "ERROR", str(exc)[:180]

        return None, None

    @staticmethod
    def _failed(
        wan: dict,
        status: str,
        error: str,
    ) -> ProviderState:
        metrics = {
            "ping_ms": None,
            "jitter_ms": None,
            "loss_percent": None,
            "download_mbps": None,
            "upload_mbps": None,
        }
        scores = {"score": 0.0, "parts": {}}
        return ProviderState(
            wan["name"],
            wan["interface"],
            wan.get("gateway", "auto"),
            int(wan["table"]),
            False,
            metrics,
            scores,
            status,
            error,
        )

    def test_one(self, wan: dict) -> ProviderState:
        try:
            status, error = self._interface_problem(wan["interface"])
            if status:
                return self._failed(wan, status, error or "Неизвестная ошибка")

            targets = self.scoring.get("ping_targets") or ["1.1.1.1"]
            results = [
                ping_host(
                    target,
                    count=3,
                    timeout=2,
                    interface=wan["interface"],
                )
                for target in targets
            ]

            for target, result in zip(targets, results):
                if not result.ok:
                    return self._failed(
                        wan,
                        "ERROR",
                        f"Проверка {target}: {result.error or 'ping не прошёл'}",
                    )

            metrics = {
                "ping_ms": sum(item.avg_ms for item in results) / len(results),
                "jitter_ms": sum(
                    item.jitter_ms if item.jitter_ms is not None else 0
                    for item in results
                ) / len(results),
                "loss_percent": sum(
                    item.loss_percent for item in results
                ) / len(results),
                "download_mbps": None,
                "upload_mbps": None,
            }
            score, parts = calculate_score(metrics, self.scoring)

            return ProviderState(
                wan["name"],
                wan["interface"],
                wan.get("gateway", "auto"),
                int(wan["table"]),
                True,
                metrics,
                {"score": score, "parts": parts},
                "ONLINE",
                None,
            )
        except Exception as exc:
            return self._failed(
                wan,
                "ERROR",
                f"Ошибка анализа WAN: {str(exc)[:180]}",
            )

    def test_all(self) -> list[ProviderState]:
        return [self.test_one(wan) for wan in self.wans]
