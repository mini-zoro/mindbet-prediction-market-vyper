#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VYPER_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"

if [[ -x "$VYPER_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$VYPER_DIR/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

export VYPER_FRONTEND_HOST="${VYPER_FRONTEND_HOST:-127.0.0.1}"
export VYPER_FRONTEND_PORT="${VYPER_FRONTEND_PORT:-13400}"
export VYPER_API_PORT="${VYPER_API_PORT:-18188}"
export VYPER_ANVIL_PORT="${VYPER_ANVIL_PORT:-28545}"

exec "$PYTHON_BIN" "$SCRIPT_DIR/serve-frontend-vyper.py" "$@"
