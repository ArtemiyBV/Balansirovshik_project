#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
WHEELHOUSE="$ROOT/wheelhouse"
mkdir -p "$WHEELHOUSE"
PYTHON_BIN="${PYTHON_BIN:-python3}"
COMMON_ARGS=(
  --dest "$WHEELHOUSE"
  --only-binary=:all:
  --platform manylinux2014_x86_64
  --platform manylinux_2_17_x86_64
  --python-version 310
  --implementation cp
  --abi cp310
  --abi abi3
  --abi none
  --retries 3
  --timeout 60
  -r "$ROOT/requirements.txt"
)

if [[ -n "${PIP_INDEX_URL:-}" ]]; then
  INDEXES=("$PIP_INDEX_URL")
else
  INDEXES=(
    "https://pypi.org/simple"
    "https://pypi.tuna.tsinghua.edu.cn/simple"
    "https://mirrors.aliyun.com/pypi/simple/"
  )
fi

for index in "${INDEXES[@]}"; do
  echo "Пробую скачать wheels из $index"
  if "$PYTHON_BIN" -m pip download "${COMMON_ARGS[@]}" --index-url "$index"; then
    echo "Готово. Wheels сохранены в: $WHEELHOUSE"
    echo "Перенесите весь каталог проекта на Ubuntu Server 22.04 x86_64."
    exit 0
  fi
  echo "Источник не сработал; переключаюсь на следующий."
done

echo "Не удалось скачать полный набор wheels ни из одного источника." >&2
exit 1
