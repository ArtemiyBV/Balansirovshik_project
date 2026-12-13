

from __future__ import annotations

import re
import shutil
import socket
import subprocess

NETBIOS_NAME_PATTERN = re.compile(
    r"^\s*([A-Za-z0-9_.-]{1,15})\s+<(?:00|20)>\s+-\s+(.*)$"
)
NEIGHBOR_PATTERN = re.compile(
    r"(?P<ip>\S+)\s+dev\s+(?P<dev>\S+)"
    r"(?:\s+lladdr\s+(?P<mac>[0-9a-fA-F:]{17}))?\s+"
    r"(?P<state>\S+)"
)

def _netbios_name(ip_address: str) -> str:
    if not shutil.which("nmblookup"):
        return ""

    try:
        result = subprocess.run(
            ["nmblookup", "-A", str(ip_address)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""

    if result.returncode not in (0, 1):
        return ""

    for line in (result.stdout or "").splitlines():
        match = NETBIOS_NAME_PATTERN.match(line)
        if not match:
            continue

        name, flags = match.groups()
        if "<GROUP>" in flags or "<ACTIVE>" not in flags:
            continue
        if name.upper() in ("WORKGROUP", "MSHOME"):
            continue
        return name

    return ""

def _hostname(ip_address: str) -> str:
    name = _netbios_name(ip_address)
    if name:
        return name

    try:
        return socket.gethostbyaddr(ip_address)[0].split(".")[0]
    except OSError:
        return ""

def discover_clients(
    lan_interface: str | None = None,
    reachable_only: bool = True,
    resolve_names: bool = False,
) -> list[dict[str, str]]:
    try:
        result = subprocess.run(
            ["ip", "neigh", "show"],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []

    clients = []
    own_addresses: set[str] = set()
    if lan_interface:
        try:
            import psutil
            own_addresses = {
                address.address
                for address in psutil.net_if_addrs().get(lan_interface, [])
                if getattr(address.family, "name", "") == "AF_INET"
            }
        except Exception:
            own_addresses = set()
    for line in result.stdout.splitlines():
        match = NEIGHBOR_PATTERN.match(line)
        if not match:
            continue

        ip_address = match.group("ip")
        interface = match.group("dev")
        mac_address = match.group("mac")
        neighbor_state = match.group("state").upper()

        if not mac_address or ":" in ip_address or ip_address in own_addresses:
            continue
        if lan_interface and interface != lan_interface:
            continue
        if reachable_only and neighbor_state != "REACHABLE":
            continue

        clients.append(
            {
                "ip": ip_address,
                "interface": interface,
                "mac": mac_address.lower(),
                "state": neighbor_state,
                "hostname": _hostname(ip_address) if resolve_names else "",
            }
        )

    unique_clients = {client["ip"]: client for client in clients}
    return list(unique_clients.values())
