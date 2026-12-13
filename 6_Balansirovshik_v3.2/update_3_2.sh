set -Eeuo pipefail

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TARGET_ARG="${1:-}"

if [[ "$EUID" -ne 0 ]]; then
  echo "Запустите с sudo: sudo bash update_3_2.sh /путь/к/текущему/проекту" >&2
  exit 1
fi
if [[ -z "$TARGET_ARG" || ! -d "$TARGET_ARG" ]]; then
  echo "Укажите существующую папку проекта: sudo bash update_3_2.sh /путь/к/проекту" >&2
  exit 1
fi

TARGET_DIR="$(cd "$TARGET_ARG" && pwd -P)"
if [[ "$SOURCE_DIR" == "$TARGET_DIR" ]]; then
  echo "Распакуйте архив 3.2 отдельно от рабочей установки." >&2
  exit 1
fi
if [[ ! -f "$TARGET_DIR/config.yaml" || ! -d "$TARGET_DIR/backend" ]]; then
  echo "Не найдена действующая установка Балансировщика: $TARGET_DIR" >&2
  exit 1
fi

BACKUP_ROOT="/var/backups/balansirovshik"
STAMP="$(TZ=Europe/Moscow date '+%Y%m%d-%H%M%S')"
BACKUP_FILE="$BACKUP_ROOT/before-3.2-update-$STAMP.tar.gz"
mkdir -p "$BACKUP_ROOT"

if [[ -x "$TARGET_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$TARGET_DIR/.venv/bin/python"
elif [[ -x "$TARGET_DIR/venv/bin/python" ]]; then
  PYTHON_BIN="$TARGET_DIR/venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

SERVICE_WAS_ACTIVE=0
UPDATE_STARTED=0
UPDATE_COMPLETED=0

rollback_on_failure() {
  local exit_code=$?
  if [[ "$exit_code" -ne 0 && "$UPDATE_STARTED" -eq 1 && "$UPDATE_COMPLETED" -eq 0 ]]; then
    echo "Обновление не прошло проверку. Восстанавливаю файлы проекта..." >&2
    systemctl stop balansirovshik.service >/dev/null 2>&1 || true

    for directory in analyzer automation backend network providers static storage system tests utils scripts; do
      rm -rf "$TARGET_DIR/$directory"
    done
    for file in backup.py main.py restore.py setup.py requirements.txt install.sh \
      README.md CHANGELOG_3_1_RU.md CHANGELOG_3_1_1_RU.md CHANGELOG_3_2_RU.md PATCH_NOTES_RU.txt PATCH_NOTES_3_2_RU.txt TEST_REPORT_RU.txt TEST_REPORT_3_1_1_RU.txt TEST_REPORT_3_2_RU.txt \
      UPGRADE_3_1.md update_3_1_0.sh update_3_1_1.sh update_3_2.sh; do
      rm -f "$TARGET_DIR/$file"
    done
    if [[ -s "$BACKUP_FILE" ]]; then
      tar -xzf "$BACKUP_FILE" -C "$(dirname "$TARGET_DIR")" || true
    fi
    if [[ "$SERVICE_WAS_ACTIVE" -eq 1 ]]; then
      systemctl start balansirovshik.service || true
    fi
    echo "Резервная копия: $BACKUP_FILE" >&2
  fi
  exit "$exit_code"
}
trap rollback_on_failure EXIT

printf 'Создаю резервную копию %s\n' "$BACKUP_FILE"
tar -czf "$BACKUP_FILE" \
  --exclude='*/.venv' \
  --exclude='*/venv' \
  --exclude='*/__pycache__' \
  --exclude='*/.pytest_cache' \
  -C "$(dirname "$TARGET_DIR")" "$(basename "$TARGET_DIR")"

if systemctl is-active --quiet balansirovshik.service >/dev/null 2>&1; then
  SERVICE_WAS_ACTIVE=1
  echo "Останавливаю только веб-службу balansirovshik.service..."
  systemctl stop balansirovshik.service
fi

UPDATE_STARTED=1
for directory in analyzer automation backend network providers static storage system tests utils scripts; do
  if [[ -d "$SOURCE_DIR/$directory" ]]; then
    rm -rf "$TARGET_DIR/$directory"
    cp -a "$SOURCE_DIR/$directory" "$TARGET_DIR/"
  fi
done

for file in backup.py main.py restore.py setup.py requirements.txt install.sh \
  README.md CHANGELOG_3_1_RU.md CHANGELOG_3_1_1_RU.md CHANGELOG_3_2_RU.md PATCH_NOTES_RU.txt PATCH_NOTES_3_2_RU.txt TEST_REPORT_RU.txt TEST_REPORT_3_1_1_RU.txt TEST_REPORT_3_2_RU.txt \
  UPGRADE_3_1.md update_3_1_0.sh update_3_1_1.sh update_3_2.sh; do
  if [[ -f "$SOURCE_DIR/$file" ]]; then
    cp -a "$SOURCE_DIR/$file" "$TARGET_DIR/"
  fi
done

for protected in config.yaml clients.json data .venv venv; do
  if [[ -e "$TARGET_DIR/$protected" ]]; then
    echo "Сохранено без изменений: $TARGET_DIR/$protected"
  fi
done

printf 'Проверяю синтаксис Python...\n'
"$PYTHON_BIN" -m compileall -q \
  "$TARGET_DIR/backend" "$TARGET_DIR/analyzer" "$TARGET_DIR/automation" \
  "$TARGET_DIR/network" "$TARGET_DIR/providers" "$TARGET_DIR/storage" \
  "$TARGET_DIR/system" "$TARGET_DIR/utils"

if command -v node >/dev/null 2>&1; then
  node --check "$TARGET_DIR/static/app.js"
fi

printf 'Проверяю импорт приложения...\n'
PYTHONPATH="$TARGET_DIR" "$PYTHON_BIN" - <<'PY'
from backend.main import VERSION, app
assert VERSION == "3.2", VERSION
assert app.version == VERSION
print(f"Backend {VERSION}: импорт успешен")
PY

if [[ "$SERVICE_WAS_ACTIVE" -eq 1 ]]; then
  echo "Запускаю веб-службу..."
  systemctl start balansirovshik.service
  systemctl is-active --quiet balansirovshik.service

  PORT="$(PYTHONPATH="$TARGET_DIR" "$PYTHON_BIN" - <<'PY'
import yaml
from pathlib import Path
config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8")) or {}
print(int(config.get("app", {}).get("port", 8080)))
PY
)"
  HEALTH_OK=0
  for attempt in $(seq 1 20); do
    if PYTHONPATH="$TARGET_DIR" "$PYTHON_BIN" - "$PORT" <<'PY'
import json
import sys
import urllib.request
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{int(sys.argv[1])}/api/health", timeout=2) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("ok") and payload.get("version") == "3.2":
        print("HTTP health check: OK")
        raise SystemExit(0)
except Exception:
    pass
raise SystemExit(1)
PY
    then
      HEALTH_OK=1
      break
    fi
    sleep 1
  done
  if [[ "$HEALTH_OK" -ne 1 ]]; then
    echo "Health-check версии 3.2 не прошёл." >&2
    exit 1
  fi
  echo "Служба работает и API сообщает версию 3.2."
else
  echo "Сервис до обновления не был активен: не запускаю его автоматически."
fi

UPDATE_COMPLETED=1
echo "Обновление 3.2 завершено."
echo "Резервная копия: $BACKUP_FILE"
echo "config.yaml, clients.json, data и виртуальное окружение сохранены."
echo "Netplan, UFW, nftables, policy routing и сетевые адреса этим скриптом не изменялись."
