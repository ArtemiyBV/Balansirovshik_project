

from __future__ import annotations

import ipaddress
import re
import subprocess

import psutil

def list_interfaces() -> list[dict]:
    addresses_by_interface = psutil.net_if_addrs()
    statistics_by_interface = psutil.net_if_stats()
    interfaces = []

    for name, addresses in addresses_by_interface.items():
        statistics = statistics_by_interface.get(name)
        ipv4_addresses = []
        ipv6_addresses = []

        for address in addresses:
            family = getattr(address.family, "name", str(address.family))
            if family == "AF_INET":
                ipv4_addresses.append(address.address)
            elif family == "AF_INET6":
                ipv6_addresses.append(address.address)

        interfaces.append(
            {
                "name": name,
                "up": bool(statistics.isup) if statistics else False,
                "speed_mbps": (
                    statistics.speed
                    if statistics and statistics.speed > 0
                    else 0
                ),
                "ipv4": ipv4_addresses,
                "ipv6": ipv6_addresses,
            }
        )

    return interfaces

def default_routes() -> list[dict]:
    try:
        result = subprocess.run(
            ["ip", "-4", "route", "show", "default"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []

    routes = []
    pattern = re.compile(
        r"default(?: via (\S+))? dev (\S+)"
        r"(?: proto (\S+))?(?: metric (\d+))?"
    )
    for line in result.stdout.splitlines():
        match = pattern.search(line)
        if not match:
            continue

        gateway, interface, protocol, metric = match.groups()
        routes.append(
            {
                "gateway": gateway or "",
                "interface": interface,
                "proto": protocol or "",
                "metric": int(metric or 0),
                "raw": line,
            }
        )

    return routes

def route_for_interface(interface: str) -> list[str]:
    try:
        result = subprocess.run(
            ["ip", "-4", "route", "show", "dev", interface],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []

    return result.stdout.splitlines()

def discover_roles() -> dict:
    interfaces = list_interfaces()
    routes = default_routes()
    default_interfaces = {route["interface"] for route in routes}
    candidates = []

    for interface in interfaces:
        has_private_ipv4 = any(
            ipaddress.ip_address(address).is_private
            for address in interface["ipv4"]
        )
        has_default_route = interface["name"] in default_interfaces
        score = (
            (2 if interface["up"] else 0)
            + (4 if has_default_route else 0)
            + (1 if has_private_ipv4 else 0)
        )
        reasons = []
        if interface["up"]:
            reasons.append("link UP")
        if has_default_route:
            reasons.append("есть default route")
        if has_private_ipv4:
            reasons.append("private IPv4")

        candidates.append(
            {
                "role_score": score,
                "reasons": reasons,
            }
        )

    wan_candidates = sorted(
        candidates,
        key=lambda item: item["role_score"],
        reverse=True,
    )
    lan_candidates = sorted(
        [
            item
            for item in candidates
            if item["name"] not in default_interfaces
        ],
        key=lambda item: (item["up"], len(item["ipv4"])),
        reverse=True,
    )

    return {
        "interfaces": interfaces,
        "default_routes": routes,
        "wan_candidates": wan_candidates,
        "lan_candidates": lan_candidates,
    }
