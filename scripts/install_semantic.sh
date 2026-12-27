#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"

"$PYTHON_BIN" -m venv "$ROOT_DIR/.venv"
"$ROOT_DIR/.venv/bin/python" -m pip install -i "$PIP_INDEX_URL" -r "$ROOT_DIR/requirements-semantic.txt"
"$ROOT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/download_semantic_model.py"

echo "语义检索安装完成。运行 $ROOT_DIR/start.sh 即可启动。"
