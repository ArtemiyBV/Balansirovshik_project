

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

@dataclass
class PingResult:
    avg_ms: float | None
    jitter_ms: float | None
    loss_percent: float | None
    ok: bool = False
    error: str | None = None

def calculate_jitter(samples: list[float]) -> float | None:
    if len(samples) < 2:
        return None

    differences = [
        abs(samples[index] - samples[index - 1])
        for index in range(1, len(samples))
    ]
    return sum(differences) / len(differences)

def ping_host(
    host: str,
    count: int = 3,
    timeout: int = 2,
    interface: str | None = None,
) -> PingResult:
    command = [
        "ping", "-4", "-n", "-c", str(count), "-W", str(timeout)
    ]
    if interface:
        command.extend(["-I", str(interface)])
    command.append(str(host))

    environment = os.environ.copy()
    environment["LC_ALL"] = "C"

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=count * (timeout + 1) + 2,
            env=environment,
            check=False,
        )
    except FileNotFoundError:
        return PingResult(None, None, None, False, "Команда ping не найдена")
    except subprocess.TimeoutExpired:
        return PingResult(
            None, None, None, False, "Истекло время ожидания ping"
        )
    except OSError as exc:
        return PingResult(
            None, None, None, False, f"Не удалось выполнить ping: {exc}"
        )

    output = (result.stdout or "") + (result.stderr or "")
    loss_match = re.search(r"(\d+(?:\.\d+)?)% packet loss", output)
    if not loss_match:
        lines = output.strip().splitlines()
        error = (
            lines[-1]
            if lines
            else "Не удалось разобрать результат ping"
        )
        return PingResult(None, None, None, False, error[:200])

    loss_percent = float(loss_match.group(1))
    samples = [
        float(value)
        for value in re.findall(r"time[=<]([\d.]+)\s*ms", output)
    ]
    average_match = re.search(
        r"=\s*([\d.]+)\s*/\s*([\d.]+)\s*/\s*([\d.]+)\s*/",
        output,
    )
    average = (
        float(average_match.group(2))
        if average_match
        else (sum(samples) / len(samples) if samples else None)
    )
    jitter = calculate_jitter(samples)

    if loss_percent >= 100 or average is None:
        return PingResult(
            None,
            jitter,
            loss_percent,
            False,
            f"Нет ответов от {host}",
        )

    return PingResult(average, jitter, loss_percent, True, None)
