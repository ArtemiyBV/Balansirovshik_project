import ipaddress
import subprocess
import re
import re
import re

class RoutingError(RuntimeError):
    pass

class LinuxRouter:
    def __init__(self, dry_run=False):
        self.dry_run = dry_run

    def run(self, *args, check=True):
        cmd = ["ip", *map(str, args)]
        if self.dry_run:
            print("[DRY-RUN]", " ".join(cmd))
            return ""

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        if check and proc.returncode != 0:
            raise RoutingError(
                f"Команда {' '.join(cmd)} завершилась с кодом {proc.returncode}: "
                f"{proc.stderr.strip()}"
            )
        return proc.stdout.strip()

    def setup_wan_table(self, wan):
        iface = wan["interface"]
        gateway = str(wan.get("gateway", "auto"))
        table = int(wan["table"])
        if gateway.lower() in ("auto", "dhcp", ""):
            if self.dry_run:
                print(f"[DRY-RUN] gateway для {iface} будет определён из DHCP-маршрута")
                return
            proc = subprocess.run(["ip", "-4", "route", "show", "default", "dev", iface], capture_output=True, text=True)
            match = re.search(r"\bvia\s+(\d+(?:\.\d+){3})", proc.stdout)
            if not match:
                raise RoutingError(f"Не найден шлюз DHCP для {iface}. Проверьте подключение провайдера.")
            gateway = match.group(1)
        self.run("route", "replace", "default", "via", gateway, "dev", iface, "table", table)

    def set_client_wan(self, client_ip, wan):
        table = int(wan["table"])
        priority = 10000 + table

        existing = self.run("rule", "show", check=False)
        for line in existing.splitlines():
            match = re.match(r"\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b", line)
            if not match:
                continue
            old_priority = int(match.group(1))
            source = match.group(2).split("/")[0]
            if source == client_ip and 10000 <= old_priority < 11000:
                self.run("rule", "del", "priority", old_priority, check=False)

        self.run(
            "rule", "add", "from", client_ip,
            "priority", priority, "lookup", table
        )

    def clear_client_rule(self, client_ip, wan):
        table = int(wan["table"])
        priority = 10000 + table
        self.run(
            "rule", "del", "from", client_ip,
            "priority", priority, check=False
        )

    def enable_forwarding(self):
        if self.dry_run:
            print("[DRY-RUN] sysctl -w net.ipv4.ip_forward=1")
            return

        proc = subprocess.run(
            ["sysctl", "-w", "net.ipv4.ip_forward=1"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RoutingError(proc.stderr.strip())

    def show_rules(self):
        return self.run("rule", "show", check=False)
