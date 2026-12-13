

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

IP_PATTERN = re.compile(r"\b(?:src|dst)=([0-9a-fA-F:.]+)")
BYTE_PATTERN = re.compile(r"\bbytes=(\d+)")

class ClientTrafficMonitor:


    def __init__(self, conntrack_path: str | Path = "/proc/net/nf_conntrack") -> None:
        self.conntrack_path = Path(conntrack_path)
        self.accounting_path = Path("/proc/sys/net/netfilter/nf_conntrack_acct")
        self.previous: dict[str, int] = {}
        self.previous_at: float | None = None
        self.last_rates: dict[str, float] = {}
        self.last_upload_rates: dict[str, float] = {}
        self.last_download_rates: dict[str, float] = {}
        self.previous_upload: dict[str, int] = {}
        self.previous_download: dict[str, int] = {}
        self.available = False
        self.ready = False
        self.samples = 0
        self.last_sample_at: float | None = None
        self.error: str | None = None
        self.last_elapsed_seconds: float | None = None

    def _accounting_enabled(self) -> bool:
        try:
            return self.accounting_path.read_text(encoding="ascii").strip() == "1"
        except OSError:
            return False

    def _read_conntrack(self) -> str | None:
        try:
            return self.conntrack_path.read_text(encoding="utf-8", errors="replace")
        except OSError as proc_error:
            if not shutil.which("conntrack"):
                self.error = (
                    "Не найдена команда conntrack. Установите пакет conntrack. "
                    f"Дополнительная информация: {proc_error}"
                )
                return None

        try:
            result = subprocess.run(
                ["conntrack", "-L", "-o", "extended"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.error = str(exc)[:180] or "Не удалось прочитать таблицу conntrack"
            return None

        if result.returncode != 0:
            self.error = (result.stderr or "conntrack недоступен").strip()[:180]
            return None

        return result.stdout

    def sample(self, allowed_ips: set[str] | None = None) -> dict[str, float]:

        raw = self._read_conntrack()
        now = time.monotonic()

        if raw is None:
            self.available = False
            self.ready = False
            self.last_rates = {}
            self.last_upload_rates = {}
            self.last_download_rates = {}
            return {}

        totals: dict[str, int] = {}
        upload_totals: dict[str, int] = {}
        download_totals: dict[str, int] = {}
        has_counters = False

        for line in raw.splitlines():
            addresses = IP_PATTERN.findall(line)
            byte_counts = [int(value) for value in BYTE_PATTERN.findall(line)]
            if byte_counts:
                has_counters = True
            if len(addresses) < 2 or not byte_counts:
                continue

            first_source, first_destination = addresses[0], addresses[1]
            if ":" in first_source or ":" in first_destination:
                continue
            if len(byte_counts) >= 2:
                forward_bytes, reply_bytes = byte_counts[0], byte_counts[1]
            else:
                forward_bytes, reply_bytes = byte_counts[0], 0

            candidates = (first_source, first_destination)
            for address in candidates:
                if allowed_ips is not None and address not in allowed_ips:
                    continue
                if address == first_source:
                    upload_bytes, download_bytes = forward_bytes, reply_bytes
                else:
                    download_bytes, upload_bytes = forward_bytes, reply_bytes
                totals[address] = totals.get(address, 0) + upload_bytes + download_bytes
                upload_totals[address] = upload_totals.get(address, 0) + upload_bytes
                download_totals[address] = download_totals.get(address, 0) + download_bytes

        if not has_counters and not self._accounting_enabled():
            self.available = False
            self.ready = False
            self.error = (
                "conntrack accounting не включён или счётчики недоступны"
            )
            self.last_rates = {}
            self.last_upload_rates = {}
            self.last_download_rates = {}
            return {}

        rates: dict[str, float] = {}
        upload_rates: dict[str, float] = {}
        download_rates: dict[str, float] = {}
        elapsed = max(0.1, now - self.previous_at) if self.previous_at is not None else None
        self.last_elapsed_seconds = elapsed
        if elapsed is not None:
            for address, total_bytes in totals.items():
                previous_total = self.previous.get(address)
                previous_upload = self.previous_upload.get(address)
                previous_download = self.previous_download.get(address)
                if previous_total is None or previous_upload is None or previous_download is None:
                    continue
                upload_delta = upload_totals.get(address, 0) - previous_upload
                download_delta = download_totals.get(address, 0) - previous_download
                if total_bytes < previous_total or upload_delta < 0 or download_delta < 0:
                    upload_delta = 0
                    download_delta = 0
                rates[address] = (upload_delta + download_delta) * 8.0 / elapsed / 1_000_000.0
                upload_rates[address] = upload_delta * 8.0 / elapsed / 1_000_000.0
                download_rates[address] = download_delta * 8.0 / elapsed / 1_000_000.0

            if allowed_ips is not None:
                for address in allowed_ips:
                    rates.setdefault(address, 0.0)
                    upload_rates.setdefault(address, 0.0)
                    download_rates.setdefault(address, 0.0)

        self.previous = dict(totals)
        self.previous_upload = dict(upload_totals)
        self.previous_download = dict(download_totals)
        self.last_rates = rates
        self.last_upload_rates = upload_rates
        self.last_download_rates = download_rates
        self.available = True
        self.samples += 1
        self.last_sample_at = time.time()
        self.ready = self.samples >= 2
        self.error = None
        self.previous_at = now
        return rates

    def status(self) -> dict[str, object]:
        return {
            "available": self.available,
            "ready": self.ready,
            "samples": self.samples,
            "last_sample_at": self.last_sample_at,
            "error": self.error,
            "rates_mbps": dict(self.last_rates),
            "upload_mbps": dict(self.last_upload_rates),
            "download_mbps": dict(self.last_download_rates),
            "interval_seconds": self.last_elapsed_seconds,
        }
