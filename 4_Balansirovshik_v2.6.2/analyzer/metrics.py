import os
import re
import subprocess
from dataclasses import dataclass
from typing import Optional

@dataclass
class PingResult:
    avg_ms: Optional[float]
    jitter_ms: Optional[float]
    loss_percent: Optional[float]
    ok: bool = False
    error: Optional[str] = None

def ping_host(host, count=3, timeout=2, interface=None):
    cmd = ['ping', '-4', '-n', '-c', str(count), '-W', str(timeout)]
    if interface:
        cmd += ['-I', interface]
    cmd += [str(host)]

    env = os.environ.copy()
    env['LC_ALL'] = 'C'

    try:
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=count * (timeout + 1) + 2,
            env=env,
        )
    except FileNotFoundError:
        return PingResult(None, None, None, False, 'Команда ping не найдена')
    except subprocess.TimeoutExpired:
        return PingResult(None, None, None, False, 'Истекло время ожидания ping')
    except OSError as exc:
        return PingResult(None, None, None, False, 'Не удалось выполнить ping: ' + str(exc))

    output = (p.stdout or '') + (p.stderr or '')
    loss_match = re.search(r'(\d+(?:\.\d+)?)% packet loss', output)
    if not loss_match:
        detail = output.strip().splitlines()
        reason = detail[-1] if detail else 'Не удалось разобрать результат ping'
        return PingResult(None, None, None, False, reason[:200])

    loss = float(loss_match.group(1))
    rtt_match = re.search(r'=\s*([\d.]+)\s*/\s*([\d.]+)\s*/\s*([\d.]+)\s*/', output)
    if not rtt_match:
        if loss >= 100:
            return PingResult(None, None, loss, False, 'Нет ответов от ' + str(host))
        return PingResult(None, None, loss, False, 'Ответы получены, но не удалось измерить задержку')

    avg = float(rtt_match.group(2))
    maximum = float(rtt_match.group(3))
    jitter = max(0.0, maximum - avg)

    if loss >= 100:
        return PingResult(None, None, loss, False, 'Нет ответов от ' + str(host))

    return PingResult(avg, jitter, loss, True, None)
