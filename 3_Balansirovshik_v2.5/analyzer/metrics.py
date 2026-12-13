from typing import Optional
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

def _parse_ping_linux(output: str) -> PingResult:
    m = re.search(r"(\d+(?:\.\d+)?)%\s*packet loss", output)
    loss = float(m.group(1)) if m else 100.0
    times = [float(x) for x in re.findall(r"time[=<]([\d.]+)\s*ms", output)]
    if not times:
        return PingResult(None, None, loss)
    avg = statistics.mean(times)
    jitter = statistics.pstdev(times) if len(times) > 1 else 0.0
    return PingResult(avg, jitter, loss)

def ping_host(host: str, count: int = 3, timeout: int = 2, interface: Optional[str] = None) -> PingResult:
    cmd = ["ping"]
    if interface:
        cmd += ["-I", interface]
    cmd += ["-c", str(count), "-W", str(timeout), host]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=count * timeout + 3)
        return _parse_ping_linux(proc.stdout + proc.stderr)
    except (subprocess.SubprocessError, FileNotFoundError):
        return PingResult(None, None, 100.0)

def interface_bytes(interface: str):
    c = psutil.net_io_counters(pernic=True).get(interface)
    return None if c is None else (c.bytes_recv, c.bytes_sent)

def measure_throughput(interface: str, interval: float = 0.6):
    first = interface_bytes(interface)
    if first is None:
        return 0.0, 0.0
    actual = max(0.1, interval)
    time.sleep(actual)
    second = interface_bytes(interface)
    if second is None:
        return 0.0, 0.0
    rx = max(0, second[0] - first[0])
    tx = max(0, second[1] - first[1])
    return rx * 8 / actual / 1_000_000, tx * 8 / actual / 1_000_000

def tcp_probe(host: str, port: int = 443, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
