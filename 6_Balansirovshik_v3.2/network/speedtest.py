

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable

from analyzer.metrics import ping_host
from utils.timezone import moscow_time

DOWNLOAD_URL = "https://speed.cloudflare.com/__down?bytes=10000000"
UPLOAD_URL = "https://speed.cloudflare.com/__up"
INTERFACE_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
UPLOAD_SIZE = 5_000_000
UPLOAD_CHUNK_SIZE = 65_536

ProgressCallback = Callable[[str], None]

def _notify(progress: ProgressCallback | None, step: str) -> None:
    if progress is None:
        return
    try:
        progress(step)
    except Exception:
        return

def _curl(arguments: list[str], timeout: int) -> str:
    if not shutil.which("curl"):
        raise RuntimeError("Не найдена команда curl. Установите пакет curl.")
    if not arguments:
        raise ValueError("Не указан сетевой интерфейс для тестирования")

    interface = arguments[0]
    if not INTERFACE_PATTERN.fullmatch(interface):
        raise ValueError("Некорректное имя сетевого интерфейса")

    command = [
        "curl",
        "--fail",
        "--location",
        "--silent",
        "--show-error",
        "--interface",
        interface,
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Тест скорости превысил допустимое время") from exc
    except OSError as exc:
        raise RuntimeError(f"Не удалось запустить curl: {exc}") from exc

    if result.returncode != 0:
        message = (result.stderr or "Ошибка выполнения curl").strip()
        raise RuntimeError(message[:220])

    return result.stdout.strip()

def _parse_transfer_result(output: str, transfer_name: str) -> tuple[float, float]:
    try:
        transferred_bytes, duration = map(float, output.split())
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Не удалось разобрать результат теста {transfer_name}"
        ) from exc

    if transferred_bytes <= 0 or duration <= 0:
        raise RuntimeError(f"Тест {transfer_name} вернул пустой результат")

    return transferred_bytes, duration

def _create_upload_file() -> str:
    descriptor, path = tempfile.mkstemp(
        prefix="balans-speed-",
        suffix=".bin",
    )
    try:
        with os.fdopen(descriptor, "wb") as upload_file:
            chunk = b"B" * UPLOAD_CHUNK_SIZE
            remaining = UPLOAD_SIZE
            while remaining > 0:
                part = chunk[: min(len(chunk), remaining)]
                upload_file.write(part)
                remaining -= len(part)
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise

    return path

def run_speedtest(
    wan: dict[str, object],
    progress: ProgressCallback | None = None,
) -> dict[str, object]:
    interface = str(wan.get("interface", ""))
    name = str(wan.get("name", interface or "WAN"))
    if not INTERFACE_PATTERN.fullmatch(interface):
        raise ValueError("В конфигурации указано некорректное имя WAN-интерфейса")

    started = time.monotonic()

    _notify(progress, "Проверка задержки (Ping)")
    ping = ping_host(
        "1.1.1.1",
        count=4,
        timeout=2,
        interface=interface,
    )
    if not ping.ok:
        raise RuntimeError(
            "WAN не прошёл контрольный ping: "
            + str(ping.error or "нет ответа")
        )

    _notify(progress, "Измерение Download")
    download_output = _curl(
        [
            interface,
            "-o",
            "/dev/null",
            "-w",
            "%{size_download} %{time_total}",
            DOWNLOAD_URL,
        ],
        55,
    )
    download_bytes, download_seconds = _parse_transfer_result(
        download_output,
        "загрузки",
    )
    download_mbps = download_bytes * 8 / download_seconds / 1_000_000

    _notify(progress, "Измерение Upload")
    upload_path = _create_upload_file()
    try:
        upload_output = _curl(
            [
                interface,
                "-o",
                "/dev/null",
                "-w",
                "%{size_upload} %{time_total}",
                "-X",
                "POST",
                "--data-binary",
                f"@{upload_path}",
                UPLOAD_URL,
            ],
            55,
        )
    finally:
        try:
            os.unlink(upload_path)
        except OSError:
            pass

    upload_bytes, upload_seconds = _parse_transfer_result(
        upload_output,
        "отдачи",
    )
    upload_mbps = upload_bytes * 8 / upload_seconds / 1_000_000

    _notify(progress, "Тест завершён")

    return {
        "wan": name,
        "interface": interface,
        "ping_ms": round(float(ping.avg_ms), 2),
        "download_mbps": round(download_mbps, 2),
        "upload_mbps": round(upload_mbps, 2),
        "duration_seconds": round(time.monotonic() - started, 1),
        "status": "OK",
        "tested_at": moscow_time(),
    }
