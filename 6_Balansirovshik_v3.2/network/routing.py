

from __future__ import annotations

import ipaddress
import re
import shutil
import subprocess
from typing import Any

INTERFACE_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")

class RoutingError(RuntimeError):
    pass


class LinuxRouter:
    def __init__(self, dry_run: bool = False) -> None:
        self.dry_run = bool(dry_run)
        self.last_commands: list[list[str]] = []

    def _run(self, command: list[str], check: bool = True) -> str:
        arguments = [str(item) for item in command]
        self.last_commands.append(arguments)

        if self.dry_run:
            return ""

        if not shutil.which(arguments[0]):
            raise RoutingError(
                f"Не найдена системная команда: {arguments[0]}"
            )

        try:
            result = subprocess.run(
                arguments,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RoutingError(f"Не удалось выполнить {' '.join(arguments)}: {exc}") from exc

        if check and result.returncode:
            message = result.stderr or result.stdout or str(result.returncode)
            raise RoutingError(f"{' '.join(arguments)}: {message.strip()}")

        return result.stdout.strip()

    def ip(self, *arguments: str, check: bool = True) -> str:
        return self._run(["ip", *arguments], check=check)

    def enable_forwarding(self) -> None:
        self._run(["sysctl", "-w", "net.ipv4.ip_forward=1"])

    def setup_wan_table(self, wan: dict[str, Any]) -> str:
        interface = str(wan["interface"])
        table = int(wan["table"])
        gateway = str(wan.get("gateway", "auto"))

        if not INTERFACE_PATTERN.fullmatch(interface):
            raise RoutingError("Некорректное имя интерфейса")

        if gateway.lower() in ("auto", "dhcp", ""):
            default_route = self.ip(
                "-4", "route", "show", "default", "dev", interface,
                check=False,
            )
            match = re.search(r"\bvia\s+(\d+(?:\.\d+){3})", default_route)
            if not match:
                raise RoutingError(
                    f"Не найден DHCP-шлюз для {interface}; "
                    "проверьте адрес и маршрут провайдера"
                )
            gateway = match.group(1)

        try:
            gateway_address = ipaddress.IPv4Address(gateway)
        except ipaddress.AddressValueError as exc:
            raise RoutingError(f"Некорректный IPv4-шлюз: {gateway}") from exc

        address_output = self.ip(
            "-o", "-4", "addr", "show", "dev", interface, check=False
        )
        match = re.search(r"\binet\s+(\d+(?:\.\d+){3}/\d+)", address_output)
        if not match:
            raise RoutingError(
                f"На {interface} нет IPv4-адреса для таблицы {table}"
            )

        interface_address = ipaddress.ip_interface(match.group(1))
        if gateway_address not in interface_address.network:
            raise RoutingError(
                f"Шлюз {gateway_address} не входит в подсеть "
                f"{interface_address.network} интерфейса {interface}; "
                "маршрут не изменён"
            )

        self.ip(
            "-4", "route", "replace", str(interface_address.network),
            "dev", interface, "scope", "link", "src",
            str(interface_address.ip), "table", str(table),
        )
        self.ip(
            "-4", "route", "replace", "default", "via",
            str(gateway_address), "dev", interface, "table", str(table),
        )
        return str(gateway_address)

    def set_client_wan(
        self,
        client_ip: str,
        wan: dict[str, Any],
    ) -> dict[str, Any]:
        address = ipaddress.ip_address(client_ip)
        if address.version != 4 or address.is_unspecified or address.is_multicast:
            raise RoutingError("Нужен обычный IPv4 клиента")

        table = int(wan["table"])
        priority = 10000 + table
        rules = self.ip("-4", "rule", "show", check=False)

        for line in rules.splitlines():
            match = re.match(
                r"\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b",
                line,
            )
            if not match:
                continue

            rule_priority = int(match.group(1))
            rule_address = match.group(2).split("/")[0]
            if rule_address == str(address) and 10000 <= rule_priority < 11000:
                self.ip(
                    "-4", "rule", "del", "priority", str(rule_priority),
                    check=False,
                )

        self.ip(
            "-4", "rule", "add", "from", str(address),
            "priority", str(priority), "lookup", str(table),
        )
        return {
            "client_ip": str(address),
            "table": table,
            "priority": priority,
            "dry_run": self.dry_run,
        }

    def remove_client_rules(self, client_ip: str) -> None:
        address = ipaddress.ip_address(client_ip)
        rules = self.ip("-4", "rule", "show", check=False)

        for line in rules.splitlines():
            match = re.match(
                r"\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b",
                line,
            )
            if not match:
                continue

            priority = int(match.group(1))
            rule_address = match.group(2).split("/")[0]
            if rule_address == str(address) and 10000 <= priority < 11000:
                self.ip(
                    "-4", "rule", "del", "priority", str(priority),
                    check=False,
                )

    def verify_client_rule(self, client_ip: str, table: int) -> bool:
        rules = self.ip("-4", "rule", "show", check=False)
        expected = f"from {client_ip}"
        table_reference = f"lookup {int(table)}"
        return any(
            expected in line and table_reference in line
            for line in rules.splitlines()
        )

    def show_state(self) -> dict[str, str]:
        return {
            "rules": self.ip("-4", "rule", "show", check=False),
            "routes": self.ip("-4", "route", "show", check=False),
            "forwarding": self._run(
                ["sysctl", "-n", "net.ipv4.ip_forward"],
                check=False,
            ),
        }

