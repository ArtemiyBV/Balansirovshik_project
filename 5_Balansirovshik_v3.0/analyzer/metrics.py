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

def calculate_jitter(samples):
    if len(samples) < 2:
        return None
    return sum(abs(samples[i] - samples[i-1]) for i in range(1, len(samples))) / (len(samples)-1)

def ping_host(host, count=3, timeout=2, interface=None):
    cmd=['ping','-4','-n','-c',str(count),'-W',str(timeout)]
    if interface: cmd += ['-I',str(interface)]
    cmd += [str(host)]
    env=os.environ.copy(); env['LC_ALL']='C'
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=count*(timeout+1)+2,env=env,check=False)
    except FileNotFoundError:
        return PingResult(None,None,None,False,'Команда ping не найдена')
    except subprocess.TimeoutExpired:
        return PingResult(None,None,None,False,'Истекло время ожидания ping')
    except OSError as exc:
        return PingResult(None,None,None,False,'Не удалось выполнить ping: '+str(exc))
    output=(p.stdout or '')+(p.stderr or '')
    loss_match=re.search(r'(\d+(?:\.\d+)?)% packet loss',output)
    if not loss_match:
        lines=output.strip().splitlines()
        return PingResult(None,None,None,False,(lines[-1] if lines else 'Не удалось разобрать результат ping')[:200])
    loss=float(loss_match.group(1))
    samples=[float(x) for x in re.findall(r'time[=<]([\d.]+)\s*ms',output)]
    avg_match=re.search(r'=\s*([\d.]+)\s*/\s*([\d.]+)\s*/\s*([\d.]+)\s*/',output)
    avg=float(avg_match.group(2)) if avg_match else (sum(samples)/len(samples) if samples else None)
    jitter=calculate_jitter(samples)
    if loss >= 100 or avg is None:
        return PingResult(None,jitter,loss,False,'Нет ответов от '+str(host))
    return PingResult(avg,jitter,loss,True,None)
