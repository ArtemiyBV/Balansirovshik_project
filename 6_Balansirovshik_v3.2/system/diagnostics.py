from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

def _run(command: list[str], timeout: float = 2.5) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""

def _check(checks: list[dict[str, str]], key: str, title: str, status: str, message: str, details: str = "") -> None:
    checks.append({"id": key, "title": title, "status": status, "message": message, "details": details})

def inspect_ssh_on_wan(config: dict[str, Any]) -> dict[str, Any]:
    active = _run(["systemctl", "is-active", "ssh"]).strip() == "active"
    installed = shutil.which("sshd") is not None or Path("/usr/sbin/sshd").exists()
    if not active:
        return {"installed": installed, "active": False, "wan_interfaces": [], "listeners": []}

    wan_ifaces = {str(item.get("interface")) for item in config.get("wan", []) if item.get("interface")}
    wan_addresses: dict[str, str] = {}
    try:
        import psutil
        for name in wan_ifaces:
            for address in psutil.net_if_addrs().get(name, []):
                if getattr(address.family, "name", "") == "AF_INET":
                    wan_addresses[address.address] = name
    except Exception:
        pass

    output = _run(["ss", "-lntp"])
    listeners: list[str] = []
    exposed_interfaces: set[str] = set()
    for line in output.splitlines():
        if "sshd" not in line and "openssh" not in line:
            continue
        columns = line.split()
        if len(columns) < 4:
            continue
        local = columns[3]
        address = local.rsplit(":", 1)[0].strip("[]")
        if address in {"*", "0.0.0.0", "::", ""}:
            exposed_interfaces.update(wan_ifaces)
            listeners.append(local)
        elif address in wan_addresses:
            exposed_interfaces.add(wan_addresses[address])
            listeners.append(local)

    return {
        "installed": installed,
        "active": True,
        "wan_interfaces": sorted(exposed_interfaces),
        "listeners": listeners,
    }

def _ip_conflicts(lan_interface: str) -> list[dict[str, str]]:
    import time

    mappings: dict[str, set[str]] = {}
    live_lease_ips: set[str] = set()
    lease_file = Path("/var/lib/misc/dnsmasq.leases")
    try:
        for line in lease_file.read_text(encoding="utf-8", errors="replace").splitlines():
            fields = line.split()
            if len(fields) < 3:
                continue
            try:
                expiry = int(fields[0])
                ip = str(ipaddress.ip_address(fields[2]))
            except (ValueError, TypeError):
                continue
            if expiry != 0 and expiry <= int(time.time()):
                continue
            mac = fields[1].lower()
            if re.fullmatch(r"[0-9a-f:]{17}", mac):
                mappings.setdefault(ip, set()).add(mac)
                live_lease_ips.add(ip)
    except OSError:
        pass

    neighbor_output = _run(["ip", "-4", "neigh", "show", "dev", lan_interface])
    for line in neighbor_output.splitlines():
        match = re.search(r"^(\d+(?:\.\d+){3}).*?lladdr\s+([0-9a-f:]{17})\s+(REACHABLE)\b", line, re.I)
        if not match:
            continue
        ip, mac, _state = match.groups()
        if ip in live_lease_ips:
            mappings.setdefault(ip, set()).add(mac.lower())

    return [
        {"ip": ip, "macs": sorted(macs)}
        for ip, macs in mappings.items()
        if len(macs) > 1
    ]

def collect_diagnostics(config: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    root = root or Path(__file__).resolve().parents[1]
    checks: list[dict[str, str]] = []

    config_file = root / "config.yaml"
    _check(checks, "config", "Конфигурация", "ok" if config_file.is_file() else "error",
           "config.yaml найден" if config_file.is_file() else "config.yaml отсутствует")

    try:
        import yaml  
        import fastapi  
        import uvicorn  
        import psutil  
        _check(checks, "dependencies", "Зависимости Python", "ok", "Основные зависимости доступны")
    except Exception as exc:
        _check(checks, "dependencies", "Зависимости Python", "error", "Не все зависимости доступны", str(exc))

    port = int(config.get("app", {}).get("port", 8080))
    sock = socket.socket()
    sock.settimeout(0.5)
    try:
        port_open = sock.connect_ex(("127.0.0.1", port)) == 0
    finally:
        sock.close()
    _check(checks, "web", "Веб-сервер", "ok" if port_open else "warning",
           f"TCP-порт {port} доступен" if port_open else f"TCP-порт {port} не принимает соединения")

    try:
        import psutil
        interface_names = set(psutil.net_if_addrs())
        interface_stats = psutil.net_if_stats()
    except Exception:
        interface_names, interface_stats = set(), {}

    lan = config.get("lan", {})
    lan_name = str(lan.get("interface") or "")
    lan_present = bool(lan_name and lan_name in interface_names)
    lan_up = bool(interface_stats.get(lan_name) and interface_stats[lan_name].isup)
    _check(checks, "lan_interface", "LAN-интерфейс", "ok" if lan_present and lan_up else "warning",
           f"{lan_name}: {'UP' if lan_up else 'DOWN/не найден'}")

    for wan in config.get("wan", []):
        interface = str(wan.get("interface") or "")
        present = interface in interface_names
        up = bool(interface_stats.get(interface) and interface_stats[interface].isup)
        _check(checks, f"wan_{wan.get('name', interface)}", f"WAN {wan.get('name', interface)}",
               "ok" if present and up else "warning",
               f"{interface}: {'UP' if up else 'DOWN/не найден'}")

    if shutil.which("dnsmasq"):
        service = _run(["systemctl", "is-active", "dnsmasq"]).strip()
        status = "ok" if service == "active" else "warning"
        _check(checks, "dnsmasq", "DNS/DHCP (dnsmasq)", status,
               "dnsmasq запущен" if service == "active" else f"dnsmasq: {service or 'состояние неизвестно'}")
    else:
        _check(checks, "dnsmasq", "DNS/DHCP (dnsmasq)", "warning", "Пакет dnsmasq не найден")

    for unit, title in (("balansirovshik.service", "Веб-служба"), ("balansirovshik-network.service", "Служба маршрутизации"), ("balansirovshik-nft.service", "Служба Firewall")):
        service_state = _run(["systemctl", "is-active", unit]).strip()
        status = "ok" if service_state == "active" else "warning"
        _check(checks, "service_" + unit.replace(".", "_"), title, status,
               f"{unit}: {service_state or 'состояние неизвестно'}")

    for unit, title in (("dnsmasq", "Ошибки DNS/DHCP"), ("balansirovshik-network", "Ошибки маршрутизации"), ("balansirovshik-nft", "Ошибки Firewall")):
        recent_log = _run(["journalctl", "-u", unit, "--since", "-10 min", "-p", "warning", "--no-pager", "-n", "8"], timeout=3.0)
        lines = [line for line in recent_log.splitlines() if line.strip()]
        _check(checks, "logs_" + unit, title, "warning" if lines else "ok",
               f"Записей с уровнем warning/error за 10 минут: {len(lines)}" if lines else "Недавних предупреждений не найдено",
               "\n".join(lines[-5:]))

    dns_file = Path("/etc/dnsmasq.d/balansirovshik.conf")
    try:
        dns_text = dns_file.read_text(encoding="utf-8")
    except OSError:
        dns_text = ""
    expected_dns = ""
    try:
        expected_dns = str(ipaddress.ip_interface(lan.get("address", "")).ip)
    except ValueError:
        pass
    local_domain = str(lan.get("domain", "bsrk.home")).strip().lower() or "bsrk.home"
    local_record_ok = bool(expected_dns and f"address=/{local_domain}/{expected_dns}" in dns_text)
    _check(checks, "local_dns", f"Локальный DNS {local_domain}",
           "ok" if local_record_ok else "warning",
           f"{local_domain} → {expected_dns}" if local_record_ok else f"Запись {local_domain} отсутствует или не совпадает с LAN IP",
           "Клиенты с вручную заданным внешним DNS могут обходить локальную запись.")

    nft = _run(["nft", "list", "table", "inet", "balansirovshik"])
    _check(checks, "firewall", "Правила nftables", "ok" if nft else "warning",
           "Таблица balansirovshik загружена" if nft else "Таблица balansirovshik не найдена или nft недоступен")

    for wan in config.get("wan", []):
        gateway_value = str(wan.get("gateway", "")).strip()
        interface = str(wan.get("interface", "")).strip()
        if not interface:
            continue
        if not gateway_value or gateway_value.lower() == "auto":
            table = str(wan.get("table", "main"))
            route_text = _run(["ip", "-4", "route", "show", "table", table, "default"])
            if not route_text:
                route_text = _run(["ip", "-4", "route", "show", "default", "dev", interface])
            match = re.search(r"\bvia\s+(\d+(?:\.\d+){3})\b", route_text)
            gateway_value = match.group(1) if match else ""
        if not gateway_value:
            _check(checks, f"gateway_{wan.get('name', interface)}", f"Шлюз {wan.get('name', interface)}",
                   "warning", f"Не удалось определить шлюз через {interface}")
            continue
        try:
            probe = subprocess.run(["ping", "-4", "-n", "-c", "1", "-W", "1", "-I", interface, gateway_value], capture_output=True, text=True, timeout=2, check=False)
            reachable = probe.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            reachable = False
        _check(checks, f"gateway_{wan.get('name', interface)}", f"Шлюз {wan.get('name', interface)}",
               "ok" if reachable else "warning",
               f"Шлюз {gateway_value} отвечает" if reachable else f"Нет ответа от {gateway_value} через {interface}")

    if lan_name:
        try:
            expected_ip = str(ipaddress.ip_interface(lan.get("address", "")).ip)
            import psutil
            actual_ips = {
                address.address
                for address in psutil.net_if_addrs().get(lan_name, [])
                if getattr(address.family, "name", "") == "AF_INET"
            }
            address_configured = expected_ip in actual_ips
        except (OSError, ValueError, ImportError):
            expected_ip, address_configured = "", False
        _check(checks, "lan_gateway", "LAN-адрес сервера", "ok" if address_configured else "warning",
               f"{expected_ip} назначен интерфейсу {lan_name}" if address_configured else "Ожидаемый LAN-IP не назначен интерфейсу")

        conflicts = _ip_conflicts(lan_name)
        _check(checks, "ip_conflicts", "Конфликты IP", "warning" if conflicts else "ok",
               f"Обнаружено конфликтов: {len(conflicts)}" if conflicts else "Пассивных признаков конфликта не обнаружено",
               "; ".join(f"{item['ip']}: {', '.join(item['macs'])}" for item in conflicts))
    else:
        conflicts = []

    ssh = inspect_ssh_on_wan(config)
    if ssh["wan_interfaces"]:
        _check(checks, "ssh_wan", "SSH на WAN", "warning",
               "SSH слушает на WAN: " + ", ".join(ssh["wan_interfaces"]),
               "Это не подтверждает доступность извне: фактический доступ зависит от firewall и вышестоящего маршрутизатора. Рекомендуется ограничить SSH доверенным LAN или выделенным интерфейсом.")
    elif ssh["active"]:
        _check(checks, "ssh_wan", "SSH на WAN", "ok", "SSH запущен, слушателей на WAN не обнаружено")
    else:
        _check(checks, "ssh_wan", "SSH на WAN", "ok", "SSH-сервер не запущен")

    warnings = sum(1 for item in checks if item["status"] == "warning")
    errors = sum(1 for item in checks if item["status"] == "error")
    return {"checks": checks, "summary": {"ok": len(checks) - warnings - errors, "warnings": warnings, "errors": errors},
            "conflicts": conflicts, "ssh": ssh}
