import re
import subprocess

def discover_clients():
    try:
        proc = subprocess.run(
            ["ip", "neigh", "show"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return []

    clients = []
    for line in proc.stdout.splitlines():
        m = re.match(
            r"(?P<ip>\S+)\s+dev\s+(?P<dev>\S+)"
            r"(?:\s+lladdr\s+(?P<mac>[0-9a-fA-F:]{17}))?"
            r"\s+(?P<state>\S+)",
            line,
        )
        if not m:
            continue
        if not m.group("mac"):
            continue
        if ":" in m.group("ip"):
            continue

        clients.append({
            "ip": m.group("ip"),
            "interface": m.group("dev"),
            "mac": m.group("mac").lower(),
            "state": m.group("state"),
        })

    unique = {}
    for c in clients:
        unique[c["ip"]] = c
    return list(unique.values())
