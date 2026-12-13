import re
import subprocess
import time

_IP_RE = re.compile(r'\b(?:src|dst)=([0-9a-fA-F:.]+)')
_BYTES_RE = re.compile(r'\bbytes=(\d+)')

class ClientTrafficMonitor:
    def __init__(self):
        self.previous = {}
        self.previous_at = None
        self.last_rates = {}
        self.available = False
        self.ready = False
        self.samples = 0
        self.error = None

    def _read_conntrack(self):
        try:
            with open('/proc/net/nf_conntrack', 'r', encoding='utf-8', errors='replace') as f:
                return f.read()
        except OSError:
            pass
        try:
            result = subprocess.run(
                ['conntrack', '-L', '-o', 'extended'],
                capture_output=True, text=True, timeout=3, check=False
            )
            if result.returncode != 0:
                self.error = (result.stderr or 'conntrack недоступен').strip()[:180]
                return None
            return result.stdout
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.error = str(exc)[:180]
            return None

    def sample(self):
        raw = self._read_conntrack()
        now = time.monotonic()
        if raw is None:
            self.available = False
            self.last_rates = {}
            return {}
        totals = {}
        saw_counters = False
        for line in raw.splitlines():
            ips = set(_IP_RE.findall(line))
            byte_values = [int(x) for x in _BYTES_RE.findall(line)]
            if byte_values:
                saw_counters = True
            if not ips or not byte_values:
                continue
            amount = sum(byte_values)
            for ip in ips:
                if ':' not in ip:  
                    totals[ip] = totals.get(ip, 0) + amount
        if not saw_counters:
            self.available = False
            self.ready = False
            self.error = 'conntrack accounting не включён или счётчики недоступны'
            self.last_rates = {}
            return {}
        rates = {}
        if self.previous_at is not None:
            elapsed = max(0.1, now - self.previous_at)
            for ip, total in totals.items():
                old = self.previous.get(ip)
                if old is not None:
                    rates[ip] = max(0.0, (total - old) * 8.0 / elapsed / 1_000_000.0)
        self.previous = totals
        self.previous_at = now
        self.last_rates = rates
        self.available = True
        self.samples += 1
        self.ready = self.samples >= 2
        self.error = None
        return rates

    def status(self):
        return {'available': self.available, 'ready': self.ready, 'error': self.error, 'rates_mbps': dict(self.last_rates)}
