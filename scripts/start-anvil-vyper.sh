#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VYPER_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
ROOT_DIR="$(cd -- "$VYPER_DIR/.." && pwd)"
DATA_DIR="$VYPER_DIR/data"

if ! command -v anvil >/dev/null 2>&1 || ! command -v cast >/dev/null 2>&1; then
  if [[ -d "$HOME/.foundry/bin" ]]; then
    export PATH="$HOME/.foundry/bin:$PATH"
  fi
fi

PORT="${VYPER_ANVIL_PORT:-28545}"
CHAIN_ID="${CHAIN_ID:-31337}"
RPC_URL="http://127.0.0.1:${PORT}"

ANVIL_PID_FILE="$DATA_DIR/anvil-${PORT}.pid"
ANVIL_LOG="$DATA_DIR/anvil-${PORT}.log"

ACTION="start"
RESTART="${ANVIL_RESTART:-0}"
for arg in "$@"; do
  case "$arg" in
    --stop)
      ACTION="stop"
      ;;
    --restart)
      RESTART="1"
      ;;
    *)
      echo "Usage: $0 [--stop|--restart]" >&2
      exit 1
      ;;
  esac
done

mkdir -p "$DATA_DIR"

pid_alive() {
  local pid="$1"
  [[ -n "$pid" && "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null
}

kill_pid_file() {
  local file="$1"
  local label="$2"
  if [[ -f "$file" ]]; then
    local pid
    pid="$(tr -d '[:space:]' < "$file" || true)"
    if pid_alive "$pid"; then
      kill "$pid" 2>/dev/null || true
      for _ in $(seq 1 20); do
        if ! pid_alive "$pid"; then
          break
        fi
        sleep 0.1
      done
      if pid_alive "$pid"; then
        kill -9 "$pid" 2>/dev/null || true
      fi
      echo "Stopped $label (PID $pid)"
    fi
    rm -f "$file"
  fi
}

stop_anvil() {
  kill_pid_file "$ANVIL_PID_FILE" "Vyper Anvil (port $PORT)"
  if command -v lsof >/dev/null 2>&1; then
    local listeners
    listeners="$(lsof -ti "tcp:${PORT}" -sTCP:LISTEN 2>/dev/null || true)"
    if [[ -n "$listeners" ]]; then
      for pid in $listeners; do
        kill "$pid" 2>/dev/null || true
      done
      sleep 0.3
    fi
  fi
}

if [[ "$ACTION" == "stop" ]]; then
  stop_anvil
  exit 0
fi

if [[ "$CHAIN_ID" != "31337" ]]; then
  echo "Refusing Vyper Anvil startup: CHAIN_ID must be 31337 (got $CHAIN_ID)" >&2
  exit 1
fi

if ! command -v anvil >/dev/null 2>&1 || ! command -v cast >/dev/null 2>&1; then
  echo "Error: Foundry anvil and cast are required (checked PATH and $HOME/.foundry/bin)." >&2
  exit 1
fi

if [[ "$RESTART" == "1" ]]; then
  stop_anvil
fi

# Check if an Anvil node is already responding on $RPC_URL.
if existing_chain="$(cast chain-id --rpc-url "$RPC_URL" 2>/dev/null)"; then
  if [[ "$existing_chain" != "$CHAIN_ID" ]]; then
    echo "Port $PORT is already serving chain $existing_chain (expected $CHAIN_ID)." >&2
    exit 1
  fi
  echo "Vyper Anvil already running on $RPC_URL (chainId=$existing_chain)"
  exit 0
fi

echo "Starting pure local Vyper Anvil on $RPC_URL (chainId=$CHAIN_ID, block-time=1s)..."
nohup anvil \
  --chain-id "$CHAIN_ID" \
  --port "$PORT" \
  --host 127.0.0.1 \
  --allow-origin "*" \
  --block-time 1 \
  --mnemonic "test test test test test test test test test test test junk" \
  --accounts 10 \
  --balance 10000 \
  --silent </dev/null > "$ANVIL_LOG" 2>&1 &
ANVIL_PID=$!
printf '%s\n' "$ANVIL_PID" > "$ANVIL_PID_FILE"

READY=0
for _ in $(seq 1 60); do
  if ! pid_alive "$ANVIL_PID"; then
    echo "Vyper Anvil exited during startup. Check $ANVIL_LOG:" >&2
    tail -n 30 "$ANVIL_LOG" >&2 || true
    rm -f "$ANVIL_PID_FILE"
    exit 1
  fi
  if actual_chain="$(cast chain-id --rpc-url "$RPC_URL" 2>/dev/null)"; then
    if [[ "$actual_chain" == "$CHAIN_ID" ]]; then
      READY=1
      break
    fi
  fi
  sleep 0.25
done

if (( ! READY )); then
  echo "Timed out waiting for Vyper Anvil at $RPC_URL" >&2
  stop_anvil
  exit 1
fi

echo "Vyper Anvil ready at $RPC_URL (PID $ANVIL_PID, log: $ANVIL_LOG)"
