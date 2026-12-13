import re
import socket
import statistics
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

import psutil

@dataclass
class PingResult:
    avg_ms: Optional[float]
    jitter_ms: Optional[float]
    loss_percent: float

def _parse_ping_linux(output: str, transmitted: int) -> PingResult:
    loss = 100.0
    m = re.search(r"(\d+(?:\.\d+)?)%\s*packet loss", output)
    if m:
        loss = float(m.group(1))

    times = [float(x) for x in re.findall(r"time[=<]([\d.]+)\s*ms", output)]
    if not times:
        return PingResult(None, None, loss)

    avg = statistics.mean(times)
    jitter = statistics.pstdev(times) if len(times) > 1 else 0.0
    return PingResult(avg, jitter, loss)

def ping_host(host: str, count: int = 4, timeout: int = 2, interface: str = None) -> PingResult:
    try:
        proc = subprocess.run(
            (["ping", "-I", interface] if interface else ["ping"]) + ["-c", str(count), "-W", str(timeout), host],
            capture_output=True,
            text=True,
            timeout=count * timeout + 3,
        )
        return _parse_ping_linux(proc.stdout + proc.stderr, count)
    except (subprocess.SubprocessError, FileNotFoundError):
        return PingResult(None, None, 100.0)

def interface_bytes(interface: str):
    counters = psutil.net_io_counters(pernic=True).get(interface)
    if counters is None:
        return None
    return counters.bytes_recv, counters.bytes_sent

def measure_throughput(interface: str, interval: float = 1.0):
    first = interface_bytes(interface)
    if first is None:
        return 0.0, 0.0

    time.sleep(max(0.1, interval))
    second = interface_bytes(interface)
    if second is None:
        return 0.0, 0.0

    rx_delta = max(0, second[0] - first[0])
    tx_delta = max(0, second[1] - first[1])

    down_mbps = rx_delta * 8 / interval / 1_000_000
    up_mbps = tx_delta * 8 / interval / 1_000_000
    return down_mbps, up_mbps

def tcp_probe(host: str, port: int = 443, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
