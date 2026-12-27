#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "启动失败：没有找到 python3，请先检查 Python 是否已安装。" >&2
  exit 1
fi

args=()
if [[ "${OPENXIYOU_NO_BROWSER:-0}" == "1" ]]; then
  args+=("--no-browser")
fi

PYTHON_BIN="python3"
if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
fi

exec "$PYTHON_BIN" "$ROOT_DIR/server.py" "${args[@]}"
