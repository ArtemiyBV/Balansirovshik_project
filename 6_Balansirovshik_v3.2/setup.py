from __future__ import annotations

import argparse
import json
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.yaml"
VERSION = "3.2"
NETPLAN = Path("/etc/netplan/99-balansirovshik.yaml")
DNSMASQ = Path("/etc/dnsmasq.d/balansirovshik.conf")
NFT = Path("/etc/nftables.d/balansirovshik.nft")
INTERFACE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")

def run(command, check=False, timeout=30):
    try:
        result = subprocess.run(
            [str(item) for item in command],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        if check:
            raise RuntimeError(
                f"Команда {' '.join(map(str, command))}: {exc}"
            ) from exc
        return subprocess.CompletedProcess(command, 127, "", str(exc))

    if check and result.returncode:
        message = result.stderr or result.stdout or f"код {result.returncode}"
        raise RuntimeError(message.strip())

    return result

def get_ifaces():
    try:
        import psutil
    except ImportError:
        psutil = None

    if psutil is not None:
        result = {}
        interface_stats = psutil.net_if_stats()
        for name, addresses in psutil.net_if_addrs().items():
            stats = interface_stats.get(name)
            ipv4_addresses = []
            ipv4_cidrs = []

            for address in addresses:
                if getattr(address.family, "name", "") != "AF_INET":
                    continue

                ipv4_addresses.append(address.address)
                if not address.netmask:
                    continue

                try:
                    interface = ipaddress.ip_interface(
                        f"{address.address}/{address.netmask}"
                    )
                except ValueError:
                    continue
                ipv4_cidrs.append(str(interface))

            result[name] = {
                "up": bool(stats.isup) if stats else False,
                "ips": ipv4_addresses,
                "cidrs": ipv4_cidrs,
            }

        return result

    links = run(["ip", "-o", "link", "show"]).stdout.splitlines()
    result = {}
    for line in links:
        match = re.match(r"\d+:\s+([^:]+):\s+<([^>]*)>", line)
        if not match:
            continue

        name = match.group(1).split("@")[0]
        flags = match.group(2).split(",")
        address_output = run(
            ["ip", "-o", "-4", "addr", "show", "dev", name]
        ).stdout
        cidrs = re.findall(
            r"\binet\s+(\d+\.\d+\.\d+\.\d+/\d+)",
            address_output,
        )
        result[name] = {
            "up": "UP" in flags,
            "ips": [item.split("/")[0] for item in cidrs],
            "cidrs": cidrs,
        }

    return result

def detect_ssh_management(found):
    connection = os.environ.get("SSH_CONNECTION", "").split()
    local_address = connection[2] if len(connection) >= 4 else ""

    remote_address = ""
    if not local_address:
        client = os.environ.get("SSH_CLIENT", "").split()
        if client:
            remote_address = client[0]

    if not local_address and not remote_address:
        session = run(["who", "-m"])
        match = re.search(
            r"\((\d{1,3}(?:\.\d{1,3}){3})\)",
            session.stdout,
        )
        if match:
            remote_address = match.group(1)

    if not local_address and remote_address:
        route = run(["ip", "-4", "route", "get", remote_address])
        match = re.search(
            r"\bsrc\s+(\d+\.\d+\.\d+\.\d+)",
            route.stdout,
        )
        if match:
            local_address = match.group(1)

    if not local_address:
        return None

    for interface, details in found.items():
        if local_address not in details.get("ips", []):
            continue

        address = next(
            (
                item
                for item in details.get("cidrs", [])
                if item.split("/")[0] == local_address
            ),
            local_address,
        )
        return {"interface": interface, "address": address}

    return None

def defaults():
    return run(["ip", "-4", "route", "show", "default"]).stdout.splitlines()

def load_config():
    try:
        config = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"config.yaml: {exc}") from exc

    config.setdefault("lan", {})
    config["lan"].setdefault("domain", "bsrk.home")
    config.setdefault("wan", [])
    config.setdefault("settings", {})
    config.setdefault("clients", {}).setdefault("assignments", {})
    config.setdefault("app", {})["version"] = VERSION
    return config

def validate(config, found=None):
    lan = config["lan"]
    lan_interface = lan.get("interface")
    if (
        not lan_interface
        or lan_interface == "lo"
        or not INTERFACE_NAME_PATTERN.fullmatch(str(lan_interface))
    ):
        raise ValueError("Укажите корректный lan.interface")

    try:
        lan_address = ipaddress.ip_interface(lan["address"])
    except (KeyError, ValueError) as exc:
        raise ValueError("lan.address должен быть IPv4/CIDR") from exc

    if lan_address.version != 4:
        raise ValueError("Поддерживается только IPv4")

    lan["subnet"] = str(lan_address.network)
    dhcp = lan.setdefault("dhcp", {})
    if dhcp.get("enabled", True):
        try:
            pool_start = ipaddress.ip_address(dhcp["start"])
            pool_end = ipaddress.ip_address(dhcp["end"])
        except (KeyError, ValueError) as exc:
            raise ValueError("Неверный DHCP-пул") from exc

        if (
            pool_start.version != 4
            or pool_end.version != 4
            or pool_start not in lan_address.network
            or pool_end not in lan_address.network
            or int(pool_start) > int(pool_end)
        ):
            raise ValueError(
                "DHCP-пул должен быть внутри LAN-подсети и start <= end"
            )
        if lan_address.ip in (pool_start, pool_end):
            raise ValueError("IP роутера не должен входить в DHCP-пул")

    providers = config.get("wan", [])
    if not providers:
        raise ValueError("Не настроен ни один WAN")

    seen_interfaces = set()
    seen_tables = set()
    seen_names = set()

    for index, provider in enumerate(providers, 1):
        interface = provider.get("interface")
        name = provider.get("name", f"ISP{index}")
        if (
            not interface
            or interface == "lo"
            or interface == lan_interface
            or not INTERFACE_NAME_PATTERN.fullmatch(str(interface))
            or interface in seen_interfaces
        ):
            raise ValueError(
                f"WAN{index}: неверный или повторяющийся интерфейс"
            )
        if not name or name in seen_names:
            raise ValueError(f"Повторяется имя WAN: {name}")

        try:
            table = int(provider["table"])
            route_metric = int(provider.get("metric", index * 10))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"WAN{index}: table/metric должны быть числами"
            ) from exc

        if not 1 <= table <= 252 or table in seen_tables:
            raise ValueError("WAN table должна быть уникальной, 1..252")
        if not 1 <= route_metric <= 32765:
            raise ValueError(f"WAN{index}: metric должна быть 1..32765")

        method = provider.get("method", "dhcp")
        if method not in ("dhcp", "static"):
            raise ValueError(f"WAN{index}: method только dhcp/static")

        if method == "static":
            try:
                address = ipaddress.ip_interface(provider["address"])
                gateway = ipaddress.IPv4Address(provider["gateway"])
            except (KeyError, ValueError) as exc:
                raise ValueError(
                    f"WAN{index}: неверные static address/gateway"
                ) from exc
            if address.version != 4 or gateway not in address.network:
                raise ValueError(
                    f"WAN{index}: шлюз должен находиться в подсети интерфейса"
                )

        provider.update(
            name=name,
            table=table,
            metric=route_metric,
        )
        seen_interfaces.add(interface)
        seen_tables.add(table)
        seen_names.add(name)

    management = config.get("management", {}) or {}
    if management:
        try:
            management_address = ipaddress.ip_interface(
                management["address"]
            )
        except (KeyError, ValueError) as exc:
            raise ValueError(
                "management.address должен быть IPv4/CIDR"
            ) from exc

        if management_address.version != 4 or not str(management.get("interface", "")).strip():
            raise ValueError(
                "management должен содержать имя интерфейса и IPv4/CIDR"
            )

    if found is not None:
        required_interfaces = [lan_interface] + [
            provider["interface"] for provider in providers
        ]
        missing = [
            interface
            for interface in required_interfaces
            if interface not in found
        ]
        if missing:
            raise ValueError(
                "Не найдены интерфейсы: " + ", ".join(missing)
            )

    return True

def build_netplan(config):
    ethernets = {}
    lan = config["lan"]
    ethernets[lan["interface"]] = {
        "dhcp4": False,
        "dhcp6": False,
        "addresses": [lan["address"]],
    }
    management = config.get("management", {}) or {}
    if management.get("interface") == lan["interface"]:
        lan_addresses = ethernets[lan["interface"]]["addresses"]
        if management["address"] not in lan_addresses:
            lan_addresses.append(management["address"])

    for provider in config["wan"]:
        if provider.get("method", "dhcp") == "static":
            interface_config = {
                "dhcp4": False,
                "dhcp6": False,
                "addresses": [provider["address"]],
                "routes": [
                    {
                        "to": "0.0.0.0/0",
                        "via": provider["gateway"],
                        "metric": provider["metric"],
                    }
                ],
            }
        else:
            interface_config = {
                "dhcp4": True,
                "dhcp6": False,
                "dhcp4-overrides": {
                    "route-metric": provider["metric"],
                },
            }

        if management.get("interface") == provider["interface"]:
            addresses = interface_config.setdefault("addresses", [])
            if management["address"] not in addresses:
                addresses.append(management["address"])

        ethernets[provider["interface"]] = interface_config

    return {
        "network": {
            "version": 2,
            "renderer": "networkd",
            "ethernets": ethernets,
        }
    }

def build_dnsmasq(config):
    lan = config["lan"]
    dhcp = lan.get("dhcp", {})
    gateway = str(ipaddress.ip_interface(lan["address"]).ip)
    domain = str(lan.get("domain", "bsrk.home")).strip().lower()
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", domain):
        raise ValueError("Некорректное имя локального домена")

    lines = [
        f"interface={lan['interface']}",
        f"listen-address={gateway}",
        "bind-dynamic",
        "domain-needed",
        "bogus-priv",
        f"address=/{domain}/{gateway}",
    ]
    if dhcp.get("enabled", True):
        lines.extend([
            f"dhcp-range={dhcp['start']},{dhcp['end']},{dhcp.get('lease_time', '12h')}",
            f"dhcp-option=3,{gateway}",
            f"dhcp-option=6,{gateway}",
        ])
    return "\n".join(lines) + "\n"

def build_nft(config):
    lan_interface = config["lan"]["interface"]
    subnet = config["lan"]["subnet"]
    lines = [
        "table inet balansirovshik {",
        " chain forward {",
        "  type filter hook forward priority filter; policy accept;",
    ]

    for provider in config["wan"]:
        lines.append(
            f'  iifname "{lan_interface}" '
            f'oifname "{provider["interface"]}" accept'
        )

    lines.extend(
        [
            "  ct state established,related accept",
            " }",
            " chain postrouting {",
            "  type nat hook postrouting priority srcnat; policy accept;",
            f"  ip saddr {subnet} masquerade",
            " }",
            "}",
        ]
    )
    return "\n".join(lines) + "\n"

def build_sysctl():
    return (
        "net.ipv4.ip_forward=1\n"
        "net.ipv4.conf.all.rp_filter=0\n"
        "net.ipv4.conf.default.rp_filter=0\n"
        "net.netfilter.nf_conntrack_acct=1\n"
    )

def atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(path.name + ".balansirovshik.tmp")
    temporary_path.write_text(content, encoding="utf-8")
    os.replace(temporary_path, path)

def backup(reason):
    result = run(
        [sys.executable, str(ROOT / "backup.py"), "--reason", reason]
    )
    if result.returncode:
        raise RuntimeError("Backup failed: " + (result.stderr or result.stdout))
    return result.stdout.strip().splitlines()[-1]

def rollback_files(snapshot_path):

    snapshot_path = Path(snapshot_path)
    manifest_path = snapshot_path / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"В резервной копии нет manifest.json: {snapshot_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for item in manifest.get("files", []):
        target = Path(item["source"])
        if item.get("exists"):
            source = Path(item["backup"])
            if not source.is_file():
                raise RuntimeError(f"Не найден файл резервной копии: {source}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        elif target.exists():
            target.unlink()
    run(["systemctl", "daemon-reload"], check=False)

def preflight(config):
    with tempfile.TemporaryDirectory(prefix="balansirovshik-") as directory:
        temporary_root = Path(directory)
        netplan_file = temporary_root / "99-balansirovshik.yaml"
        netplan_file.write_text(
            yaml.safe_dump(build_netplan(config), sort_keys=False),
            encoding="utf-8",
        )

        dnsmasq_file = temporary_root / "dnsmasq.conf"
        dnsmasq_file.write_text(
            build_dnsmasq(config),
            encoding="utf-8",
        )

        nft_file = temporary_root / "rules.nft"
        nft_file.write_text(build_nft(config), encoding="utf-8")

        if shutil.which("dnsmasq"):
            result = run(
                [
                    "dnsmasq",
                    "--test",
                    f"--conf-file={dnsmasq_file}",
                ]
            )
            if result.returncode:
                raise RuntimeError(
                    "dnsmasq validation: " + (result.stderr or result.stdout)
                )

        if shutil.which("nft"):
            existing = run(
                ["nft", "list", "table", "inet", "balansirovshik"]
            )
            if existing.returncode == 0:
                nft_file.write_text(
                    "delete table inet balansirovshik\n"
                    + nft_file.read_text(encoding="utf-8"),
                    encoding="utf-8",
                )

            result = run(["nft", "-c", "-f", str(nft_file)])
            if result.returncode:
                raise RuntimeError(
                    "nftables validation: " + (result.stderr or result.stdout)
                )

        if shutil.which("netplan"):
            root_directory = temporary_root / "root"
            netplan_directory = root_directory / "etc" / "netplan"
            netplan_directory.mkdir(parents=True)
            current_netplan_directory = Path("/etc/netplan")
            if current_netplan_directory.exists():
                for current_file in current_netplan_directory.glob("*.yaml"):
                    shutil.copy2(
                        current_file,
                        netplan_directory / current_file.name,
                    )

            shutil.copy2(
                netplan_file,
                netplan_directory / netplan_file.name,
            )
            result = run(
                [
                    "netplan",
                    "generate",
                    "--root-dir",
                    str(root_directory),
                ]
            )
            if result.returncode:
                raise RuntimeError(
                    "netplan validation: " + (result.stderr or result.stdout)
                )

def ensure_dependencies():
    required_packages = [
        "python3-venv",
        "python3-pip",
        "python3-yaml",
        "iproute2",
        "iputils-ping",
        "netplan.io",
        "nftables",
        "dnsmasq",
        "curl",
        "conntrack",
        "python3-psutil",
        "samba-common-bin",
    ]
    missing_packages = []

    for package in required_packages:
        package_status = run(
            ["dpkg-query", "-W", "-f=${Status}", package]
        )
        if (
            package_status.returncode != 0
            or "install ok installed" not in package_status.stdout
        ):
            missing_packages.append(package)

    if missing_packages:
        print(
            "Устанавливаю недостающие системные пакеты:",
            ", ".join(missing_packages),
        )
        run(["apt-get", "update"], check=True, timeout=300)
        run(
            ["apt-get", "install", "-y", *missing_packages],
            check=True,
            timeout=600,
        )

    virtual_environment = ROOT / ".venv"
    python_executable = virtual_environment / "bin" / "python"
    if not python_executable.exists():
        run(
            [sys.executable, "-m", "venv", str(virtual_environment)],
            check=True,
            timeout=120,
        )

    wheelhouse = ROOT / "wheelhouse"
    requirements = ROOT / "requirements.txt"
    offline_only = os.environ.get("BALANSIROVSHIK_OFFLINE", "0").lower() in {
        "1", "true", "yes", "да"
    }
    pip_base = [str(python_executable), "-m", "pip", "install",
                "--disable-pip-version-check", "--retries", "3",
                "--timeout", "60"]

    wheel_files = list(wheelhouse.glob("*.whl")) if wheelhouse.is_dir() else []
    if wheel_files:
        print(f"\nУстанавливаю Python-зависимости из локального wheelhouse: {wheelhouse}")
        local_result = run(
            pip_base + ["--no-index", "--find-links", str(wheelhouse),
                        "-r", str(requirements)],
            timeout=900,
        )
        if local_result.returncode == 0:
            return
        if offline_only:
            raise RuntimeError(
                "Не удалось установить зависимости из wheelhouse. "
                "Проверьте совместимость wheel-файлов с версией Python и архитектурой.\n"
                + (local_result.stderr or local_result.stdout)
            )
        print("Локального набора пакетов недостаточно; пробую сетевые источники.")
    elif offline_only:
        raise RuntimeError(
            "Включён BALANSIROVSHIK_OFFLINE=1, но каталог wheelhouse не содержит .whl-файлов."
        )

    indexes = [
        ("https://pypi.org/simple", []),
        ("https://pypi.tuna.tsinghua.edu.cn/simple", []),
        ("https://mirrors.aliyun.com/pypi/simple/", ["--trusted-host", "mirrors.aliyun.com"]),
    ]
    errors = []
    for index_url, extra_args in indexes:
        print(f"\nПробую Python-репозиторий: {index_url}")
        result = run(
            pip_base + ["--index-url", index_url] + extra_args + ["-r", str(requirements)],
            timeout=900,
        )
        if result.returncode == 0:
            return
        details = (result.stderr or result.stdout or "неизвестная ошибка").strip()
        errors.append(f"{index_url}: {details[-1800:]}")
        print("Источник недоступен или установка не удалась; переключаюсь на следующий.")

    raise RuntimeError(
        "Не удалось установить Python-зависимости ни из локального wheelhouse, "
        "ни из доступных репозиториев.\n"
        "Для полностью автономной установки поместите совместимые .whl-файлы "
        "в каталог wheelhouse и повторите запуск с BALANSIROVSHIK_OFFLINE=1.\n\n"
        + "\n\n".join(errors)
    )

def install_files(config):
    atomic_write(
        NETPLAN,
        yaml.safe_dump(build_netplan(config), sort_keys=False),
    )
    atomic_write(DNSMASQ, build_dnsmasq(config))

    atomic_write(Path("/etc/sysctl.d/99-balansirovshik.conf"), build_sysctl())
    atomic_write(NFT, build_nft(config))

    python_executable = ROOT / ".venv" / "bin" / "python"
    network_service = f"""[Unit]
Description=Balansirovshik policy routing
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart={python_executable} {ROOT}/scripts/apply-network.py
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""
    nft_service = f"""[Unit]
Description=Balansirovshik nftables rules
After=network-pre.target
Before=network-online.target

[Service]
Type=oneshot
ExecStartPre=-/usr/sbin/nft delete table inet balansirovshik
ExecStart=/usr/sbin/nft -f {NFT}
ExecReload=-/usr/sbin/nft delete table inet balansirovshik
ExecReload=/usr/sbin/nft -f {NFT}
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""
    application_service = f"""[Unit]
Description=Balansirovshik {VERSION} Web and Analyzer
After=network-online.target balansirovshik-network.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={ROOT}
ExecStart={python_executable} -m backend.run
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
"""

    atomic_write(
        Path("/etc/systemd/system/balansirovshik-network.service"),
        network_service,
    )
    atomic_write(
        Path("/etc/systemd/system/balansirovshik-nft.service"),
        nft_service,
    )
    atomic_write(
        Path("/etc/systemd/system/balansirovshik.service"),
        application_service,
    )

    run(["chmod", "+x", str(ROOT / "scripts" / "apply-network.py")], check=True)
    run(["systemctl", "daemon-reload"], check=True)

def interface_wizard(config, found):
    interfaces = list(found.items())
    if not interfaces:
        raise RuntimeError("Не удалось обнаружить сетевые интерфейсы")

    print("Выберите интерфейсы по номерам:")
    for number, (name, details) in enumerate(interfaces, 1):
        state = "UP" if details["up"] else "DOWN"
        addresses = ", ".join(details.get("ips", [])) or "-"
        print(f" {number}. {name}: {state} IP={addresses}")

    def choose(prompt, allow_many=False):
        value = input(prompt).strip()
        try:
            numbers = (
                [int(item.strip()) for item in value.split(",")]
                if allow_many
                else [int(value)]
            )
        except ValueError as exc:
            raise RuntimeError("Некорректный номер интерфейса") from exc

        if not numbers or any(
            number < 1 or number > len(interfaces)
            for number in numbers
        ):
            raise RuntimeError("Некорректный номер интерфейса")
        if len(set(numbers)) != len(numbers):
            raise RuntimeError("Интерфейс выбран несколько раз")

        return [interfaces[number - 1][0] for number in numbers]

    lan_interface = choose("Номер LAN-интерфейса: ")[0]
    wan_interfaces = choose(
        "Номера WAN-интерфейсов через запятую: ",
        allow_many=True,
    )
    if lan_interface in wan_interfaces:
        raise RuntimeError(
            "Один интерфейс нельзя одновременно назначить LAN и WAN"
        )

    lan_config = config.setdefault("lan", {})
    lan_config["interface"] = lan_interface
    if not lan_config.get("address"):
        lan_config["address"] = input(
            "IPv4/CIDR LAN (например 192.168.100.1/24): "
        ).strip()

    previous_providers = config.get("wan", [])
    providers = []
    for index, interface in enumerate(wan_interfaces, 1):
        previous = next(
            (
                provider
                for provider in previous_providers
                if provider.get("interface") == interface
            ),
            {},
        )
        default_name = previous.get("name", f"ISP{index}")
        name = input(
            f"Имя WAN для {interface} [{default_name}]: "
        ).strip() or default_name

        default_table = previous.get("table", 100 + index)
        table = int(
            input(f"Таблица маршрутизации [{default_table}]: ").strip()
            or default_table
        )
        method = (
            input(f"Получение адреса для {interface}: DHCP/static [dhcp]: ")
            .strip()
            .lower()
            or "dhcp"
        )
        if method not in ("dhcp", "static"):
            raise RuntimeError("Для WAN доступен только DHCP или static")

        provider = {
            "name": name,
            "interface": interface,
            "method": method,
            "gateway": (
                "auto"
                if method == "dhcp"
                else input("Шлюз IPv4: ").strip()
            ),
            "table": table,
            "metric": int(previous.get("metric", index * 10)),
            "capacity_mbps": float(previous.get("capacity_mbps", 100)),
        }
        if method == "static":
            provider["address"] = input("Статический IPv4/CIDR: ").strip()
        providers.append(provider)

    detected_management = detect_ssh_management(found)
    if detected_management:
        detected_interface = detected_management["interface"]
        if detected_interface in wan_interfaces:
            print(
                "\nПРЕДУПРЕЖДЕНИЕ: текущее SSH-подключение использует WAN-интерфейс "
                f"{detected_interface}. Мастер не будет переносить SSH, менять sshd "
                "или блокировать установку."
            )
            print(
                "Рекомендация: в дальнейшем ограничить SSH доверенной LAN-сетью "
                "или выделить отдельный интерфейс управления."
            )
        elif detected_interface not in {lan_interface, *wan_interfaces}:
            print(
                "\nПРЕДУПРЕЖДЕНИЕ: текущее SSH-подключение использует интерфейс "
                f"{detected_interface}, не выбранный в этом мастере. Установка "
                "не будет остановлена, но применение Netplan может повлиять "
                "на доступность текущего SSH-сеанса."
            )
        else:
            print(
                f"\nSSH-подключение обнаружено через {detected_interface}. "
                "Настройки SSH не изменяются."
            )
    else:
        print(
            "Не удалось определить текущий SSH-интерфейс. "
            "Установщик не будет менять SSH; проверьте доступ к серверу "
            "перед применением сетевых настроек."
        )

    config["wan"] = providers
    validate(config)

    if CONFIG.exists():
        backup_directory = ROOT / "data" / "config-backups"
        backup_directory.mkdir(parents=True, exist_ok=True)
        backup_file = backup_directory / f"config-before-wizard-{time.time_ns()}.yaml"
        shutil.copy2(CONFIG, backup_file)
        old_backups = sorted(
            backup_directory.glob("config-*.yaml"),
            key=lambda path: path.stat().st_mtime,
        )
        for old_backup in old_backups[:-20]:
            old_backup.unlink(missing_ok=True)

    temporary_path = CONFIG.with_suffix(".yaml.tmp")
    temporary_path.write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    os.replace(temporary_path, CONFIG)
    print(
        "Конфигурация интерфейсов сохранена. Сеть не применялась; "
        "выполните setup.py --check и setup.py --plan."
    )

def warn_active_ssh_management(config, found_interfaces):

    detected = detect_ssh_management(found_interfaces)
    if not detected:
        print(
            "Текущий SSH-интерфейс не определён. Установщик продолжит работу "
            "и не будет менять настройки SSH."
        )
        return None

    interface = detected["interface"]
    wan_interfaces = {
        str(item.get("interface"))
        for item in config.get("wan", [])
        if item.get("interface")
    }
    if interface in wan_interfaces:
        print(
            "\nПРЕДУПРЕЖДЕНИЕ: SSH сейчас работает через WAN-интерфейс "
            f"{interface}. Это повышает доступность управления со стороны "
            "внешней сети, если входящий доступ разрешён маршрутизатором/firewall."
        )
        print(
            "Совет: позднее ограничить SSH доверенной LAN-сетью или перенести "
            "управление на свободный интерфейс. Сейчас установщик ничего "
            "не меняет и не останавливает установку из-за SSH."
        )
    else:
        print(
            f"SSH-сеанс обнаружен через {interface}. Настройки SSH и адрес "
            "управления автоматически не изменяются."
        )
    return detected

def ssh_wan_warning(config):

    try:
        from system.diagnostics import inspect_ssh_on_wan
        result = inspect_ssh_on_wan(config)
    except Exception as exc:
        print("Предупреждение: не удалось проверить SSH:", exc)
        return
    if result.get("wan_interfaces"):
        print("\n!!! ВНИМАНИЕ: SSH слушает на WAN-интерфейсе(ах): "
              + ", ".join(result["wan_interfaces"]))
        print("Совет: перенесите SSH на свободный интерфейс управления "
              "или ограничьте доступ доверенной LAN-сетью.")
        print("Установщик не меняет SSH и правила доступа автоматически.")
    elif result.get("active"):
        print("SSH запущен; привязка слушателей к WAN не обнаружена.")
    elif result.get("installed"):
        print("SSH-сервер установлен, но сейчас не запущен.")

def main():
    parser = argparse.ArgumentParser(description="Балансировщик 3.2")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--wizard", action="store_true")
    args = parser.parse_args()
    backup_path = None
    network_apply_started = False
    service_units = (
        "dnsmasq",
        "balansirovshik-nft.service",
        "balansirovshik-network.service",
        "balansirovshik.service",
    )
    previous_service_states = {
        unit: run(["systemctl", "is-active", unit]).stdout.strip() == "active"
        for unit in service_units
    }

    try:
        config = load_config()
        found_interfaces = get_ifaces()

        print(
            f"=== БАЛАНСИРОВЩИК {VERSION} — SETUP ===\n"
            "Ubuntu Server 22.04 target"
        )
        ssh_wan_warning(config)
        print("\nИнтерфейсы:")
        for name, details in found_interfaces.items():
            state = "UP" if details["up"] else "DOWN"
            addresses = ", ".join(details["ips"]) or "-"
            print(f" {name}: {state} IP={addresses}")

        print("\nDefault routes:")
        for route in defaults():
            print(" ", route)

        if args.wizard:
            interface_wizard(config, found_interfaces)
            return 0

        warn_active_ssh_management(config, found_interfaces)
        validate(config, found_interfaces)

        if args.check:
            print("\nCHECK OK")
            return 0

        if args.preflight:
            preflight(config)
            print("\nPREFLIGHT OK")
            return 0

        print("\nПлан:")
        print(" LAN:", config["lan"]["interface"], config["lan"]["address"])
        for provider in config["wan"]:
            print(
                f" {provider['name']}: {provider['interface']} "
                f"{provider.get('method', 'dhcp')} table={provider['table']}"
            )
        if config.get("management"):
            management = config["management"]
            print(
                " SSH:",
                management["address"],
                "на",
                management["interface"],
            )

        if args.plan:
            print("\nPLAN: изменений нет")
            return 0

        if os.geteuid() != 0:
            raise RuntimeError("Запустите с sudo: sudo python3 setup.py")

        release = Path("/etc/os-release").read_text(encoding="utf-8")
        if 'VERSION_ID="22.04"' not in release:
            raise RuntimeError("Требуется Ubuntu Server 22.04")

        preflight(config)
        answer = input(
            "\nПроверки пройдены. Подготовить и применить настройки сейчас? [y/N]: "
        ).strip().lower()
        if answer not in ("y", "yes", "д", "да"):
            print("Отменено. Файлы и сеть не изменены.")
            return 0

        answer = input(
            "Подтверждаете netplan apply? Сеть и SSH могут временно "
            "перестать отвечать; заранее продумайте восстановление доступа. [y/N]: "
        ).strip().lower()
        if answer not in ("y", "yes", "д", "да"):
            print("Отменено до записи файлов. Текущая сеть не затронута.")
            return 0

        backup_path = Path(backup("before-setup-3.2"))
        print("Backup:", backup_path)
        ensure_dependencies()
        preflight(config)
        install_files(config)
        run(["modprobe", "nf_conntrack"], check=True)
        run(
            ["sysctl", "-p", "/etc/sysctl.d/99-balansirovshik.conf"],
            check=True,
        )

        temporary_path = CONFIG.with_suffix(".yaml.tmp")
        temporary_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        os.replace(temporary_path, CONFIG)

        run(["netplan", "generate"], check=True)
        network_apply_started = True
        run(["netplan", "apply"], check=True, timeout=60)

        run(
            ["systemctl", "enable", "--now", "dnsmasq"],
            check=True,
        )
        run(
            ["systemctl", "enable", "--now", "balansirovshik-nft.service"],
            check=True,
        )
        run(
            ["systemctl", "enable", "--now", "balansirovshik-network.service"],
            check=True,
        )
        run(
            ["systemctl", "enable", "--now", "balansirovshik.service"],
            check=True,
        )

        print("\nУстановка 3.2 завершена.")
        return 0

    except (ValueError, RuntimeError, KeyError, OSError, yaml.YAMLError) as exc:
        print("\nОШИБКА SETUP:", exc, file=sys.stderr)
        if backup_path and backup_path.is_dir():
            try:
                print("Выполняю откат файлов из резервной копии:", backup_path, file=sys.stderr)
                run(["systemctl", "stop", "balansirovshik.service"], check=False)
                rollback_files(backup_path)
                if network_apply_started:
                    run(["netplan", "generate"], check=True)
                    run(["netplan", "apply"], check=True, timeout=60)
                for unit, was_active in previous_service_states.items():
                    if was_active:
                        run(["systemctl", "restart", unit], check=False)
                    else:
                        run(["systemctl", "stop", unit], check=False)
                print("Файлы восстановлены. Проверьте SSH/маршруты и состояние служб.", file=sys.stderr)
            except Exception as rollback_error:
                print("ОШИБКА ОТКАТА:", rollback_error, file=sys.stderr)
                print("Резервная копия сохранена:", backup_path, file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
