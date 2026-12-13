from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

BACKUP_ROOT = Path("/var/backups/balansirovshik")
BACKUP_ID_PATTERN = re.compile(r"^\d{8}-\d{6}$")

def available_snapshots() -> list[Path]:
    if not BACKUP_ROOT.exists():
        return []
    return sorted(
        [path for path in BACKUP_ROOT.iterdir() if path.is_dir()],
        reverse=True,
    )

def show_snapshots(snapshots: list[Path]) -> None:
    latest_file = BACKUP_ROOT / "LATEST"
    latest_path = latest_file.read_text().strip() if latest_file.exists() else ""

    for snapshot in snapshots:
        suffix = "  <- LATEST" if str(snapshot) == latest_path else ""
        print(snapshot.name + suffix)

def restore_snapshot(snapshot: Path) -> None:
    manifest_path = snapshot / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for item in manifest.get("files", []):
        target = Path(item["source"])
        if item.get("exists"):
            backup_path = Path(item["backup"])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_path, target)
        elif target.exists():
            target.unlink()

    subprocess.run(["systemctl", "daemon-reload"], check=False)
    print("Файловая конфигурация восстановлена:", snapshot)
    print(
        "ВАЖНО: динамические маршруты ядра не восстанавливаются вслепую. "
        "Проверьте интерфейсы и конфигурацию перед перезапуском сетевых служб."
    )

def main() -> int:
    if os.geteuid() != 0:
        raise SystemExit("restore.py требует sudo/root")

    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--id")
    parser.add_argument("--confirm", action="store_true")
    arguments = parser.parse_args()

    snapshots = available_snapshots()
    if arguments.list or not arguments.id:
        show_snapshots(snapshots)
        return 0 if arguments.list else 2

    if not BACKUP_ID_PATTERN.fullmatch(arguments.id):
        raise SystemExit("Некорректный идентификатор резервной копии")

    snapshot = BACKUP_ROOT / arguments.id
    if snapshot not in snapshots:
        raise SystemExit("Копия не найдена")
    if not arguments.confirm:
        raise SystemExit("Для восстановления добавьте --confirm")

    restore_snapshot(snapshot)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
