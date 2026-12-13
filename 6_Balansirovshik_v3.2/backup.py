from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from utils.timezone import MOSCOW

ROOT = Path(__file__).resolve().parent
BACKUP_ROOT = Path("/var/backups/balansirovshik")

MANAGED_FILES = [
    ROOT / "config.yaml",
    ROOT / "clients.json",
    Path("/etc/nftables.conf"),
    Path("/etc/netplan/90-balansirovshik.yaml"),
    Path("/etc/netplan/99-balansirovshik.yaml"),
    Path("/etc/dnsmasq.d/balansirovshik.conf"),
    Path("/etc/sysctl.d/99-balansirovshik.conf"),
    Path("/etc/nftables.d/balansirovshik.nft"),
    Path("/etc/iproute2/rt_tables"),
    Path("/etc/systemd/system/balansirovshik.service"),
    Path("/etc/systemd/system/balansirovshik-network.service"),
    Path("/etc/systemd/system/balansirovshik-nft.service"),
    Path("/etc/systemd/system/balansirovshik-network.timer"),
    ROOT / "data" / "history.sqlite3",
]

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def collect_system_state() -> dict[str, str]:
    commands = {
        "routes": ["ip", "-4", "route", "show", "table", "all"],
        "rules": ["ip", "-4", "rule", "show"],
        "neighbors": ["ip", "neigh", "show"],
        "forwarding": ["sysctl", "-n", "net.ipv4.ip_forward"],
        "services": ["systemctl", "is-enabled", "balansirovshik.service"],
    }
    state = {}

    for name, command in commands.items():
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
            )
            state[name] = result.stdout
        except OSError as exc:
            state[name] = str(exc)

    return state

def snapshot(reason: str = "manual") -> Path:
    if os.geteuid() != 0:
        raise SystemExit("backup.py требует sudo/root")

    timestamp = datetime.now(MOSCOW).strftime("%Y%m%d-%H%M%S")
    destination = BACKUP_ROOT / timestamp
    files_directory = destination / "files"
    files_directory.mkdir(parents=True, exist_ok=True)

    manifest = {
        "version": "3.2",
        "created": datetime.now(MOSCOW).isoformat(timespec="seconds"),
        "reason": reason,
        "files": [],
    }

    history_database = ROOT / "data" / "history.sqlite3"
    if history_database.exists():
        try:
            connection = sqlite3.connect(str(history_database))
            try:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                connection.close()
        except sqlite3.Error:
            pass

    managed_files = list(MANAGED_FILES)
    netplan_directory = Path("/etc/netplan")
    if netplan_directory.exists():
        managed_files.extend(sorted(netplan_directory.glob("*.yaml")))
    managed_files = list(dict.fromkeys(managed_files))

    for source in managed_files:
        item = {"source": str(source), "exists": source.exists()}
        if source.exists():
            relative_name = source.as_posix().lstrip("/").replace("/", "__")
            backup_path = files_directory / relative_name
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, backup_path)
            item["backup"] = str(backup_path)
            item["sha256"] = file_sha256(source)
        manifest["files"].append(item)

    try:
        packages = subprocess.run(
            ["dpkg-query", "-W", "-f=${Package}=${Version}\\n"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except OSError:
        packages = ""

    (destination / "packages.txt").write_text(packages, encoding="utf-8")
    (destination / "network_state.json").write_text(
        json.dumps(collect_system_state(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    checksum_lines = [
        f"{item['sha256']}  {item['source']}"
        for item in manifest["files"]
        if item.get("exists")
    ]
    (destination / "checksums.sha256").write_text(
        "\n".join(checksum_lines) + "\n",
        encoding="utf-8",
    )
    (BACKUP_ROOT / "LATEST").write_text(
        str(destination),
        encoding="utf-8",
    )

    return destination

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="manual")
    arguments = parser.parse_args()

    print("Создание резервной копии...")
    print(snapshot(arguments.reason))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
