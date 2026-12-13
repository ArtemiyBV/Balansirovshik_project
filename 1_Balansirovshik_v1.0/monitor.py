import subprocess
import re
import time
import threading
import psutil

def get_interfaces():
    result = []
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()

    for name, st in stats.items():
        if not st.isup or name == "lo":
            continue

        ipv4 = None
        for addr in addrs.get(name, []):
            if getattr(addr, "family", None) == 2:
                ipv4 = addr.address
                break

        result.append({
            "name": name,
            "speed": st.speed,
            "ip": ipv4 or "-"
        })

    return result

def ping_host(host="1.1.1.1", interface=None, count=4):
    cmd = ["ping", "-c", str(count), "-W", "1"]
    if interface:
        cmd += ["-I", interface]
    cmd.append(host)

    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=count + 4
        )
        output = p.stdout + p.stderr

        loss = 100.0
        m = re.search(r"(\d+(?:\.\d+)?)%\s*packet loss", output)
        if m:
            loss = float(m.group(1))

        avg = None
        m = re.search(r"=\s*[\d.]+/([\d.]+)/[\d.]+/[\d.]+", output)
        if m:
            avg = float(m.group(1))

        jitter = None
        m = re.search(r"=\s*([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)", output)
        if m:
            jitter = float(m.group(4))

        if avg is None:
            avg = 999.0
        if jitter is None:
            jitter = 999.0

        return {
            "ping": avg,
            "jitter": jitter,
            "loss": loss,
            "ok": p.returncode == 0
        }
    except Exception:
        return {"ping": 999.0, "jitter": 999.0, "loss": 100.0, "ok": False}

def interface_bytes():
    counters = psutil.net_io_counters(pernic=True)
    return {
        name: (c.bytes_sent, c.bytes_recv)
        for name, c in counters.items()
    }

def measure_speed(interface, seconds=1.0):
    before = interface_bytes().get(interface, (0, 0))
    time.sleep(seconds)
    after = interface_bytes().get(interface, (0, 0))

    sent = max(0, after[0] - before[0]) * 8 / seconds / 1_000_000
    recv = max(0, after[1] - before[1]) * 8 / seconds / 1_000_000

    return {"upload": sent, "download": recv}

def measure_interface(interface):
    net = ping_host(interface=interface)
    speed = measure_speed(interface)

    return {
        "name": interface,
        "ping": net["ping"],
        "jitter": net["jitter"],
        "loss": net["loss"],
        "download": speed["download"],
        "upload": speed["upload"],
        "ok": net["ok"]
    }

class MonitorWorker(threading.Thread):
    def __init__(self, callback, interval=5):
        super().__init__(daemon=True)
        self.callback = callback
        self.interval = interval
        self.running = True

    def stop(self):
        self.running = False

    def run(self):
        while self.running:
            interfaces = get_interfaces()
            data = []

            for item in interfaces:
                data.append(measure_interface(item["name"]))

            self.callback(data)

            for _ in range(self.interval * 10):
                if not self.running:
                    return
                time.sleep(0.1)
