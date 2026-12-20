#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VYPER_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
DATA_DIR="$VYPER_DIR/data"

ANVIL_PORT="${VYPER_ANVIL_PORT:-28545}"
API_PORT="${VYPER_API_PORT:-18188}"
FRONTEND_PORT="${VYPER_FRONTEND_PORT:-13400}"

export VYPER_ANVIL_PORT="$ANVIL_PORT"
export VYPER_API_PORT="$API_PORT"
export VYPER_FRONTEND_PORT="$FRONTEND_PORT"

API_PID_FILE="$DATA_DIR/api-${API_PORT}.pid"
API_LOG="$DATA_DIR/api-${API_PORT}.log"
FRONTEND_PID_FILE="$DATA_DIR/frontend-${FRONTEND_PORT}.pid"
FRONTEND_LOG="$DATA_DIR/frontend-${FRONTEND_PORT}.log"
ANVIL_PID_FILE="$DATA_DIR/anvil-${ANVIL_PORT}.pid"

if [[ -x "$VYPER_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$VYPER_DIR/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

mkdir -p "$DATA_DIR"

pid_alive() {
  local pid="$1"
  [[ -n "$pid" && "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null
}

kill_tree() {
  local pid="$1"
  if ! pid_alive "$pid"; then
    return 0
  fi
  if command -v pkill >/dev/null 2>&1; then
    pkill -TERM -P "$pid" 2>/dev/null || true
  fi
  kill "$pid" 2>/dev/null || true
  for _ in $(seq 1 25); do
    if ! pid_alive "$pid"; then
      break
    fi
    sleep 0.1
  done
  if pid_alive "$pid"; then
    if command -v pkill >/dev/null 2>&1; then
      pkill -KILL -P "$pid" 2>/dev/null || true
    fi
    kill -9 "$pid" 2>/dev/null || true
  fi
}

stop_pid_file() {
  local file="$1"
  local label="$2"
  if [[ -f "$file" ]]; then
    local pid
    pid="$(tr -d '[:space:]' < "$file" || true)"
    if pid_alive "$pid"; then
      kill_tree "$pid"
      echo "Stopped $label (PID $pid)"
    fi
    rm -f "$file"
  fi
}

stop_all() {
  stop_pid_file "$FRONTEND_PID_FILE" "Vyper Frontend (port $FRONTEND_PORT)"
  stop_pid_file "$API_PID_FILE" "Vyper Go API (port $API_PORT)"
  "$SCRIPT_DIR/start-anvil-vyper.sh" --stop
}

show_status() {
  local label file pid
  for entry in \
    "Anvil (port $ANVIL_PORT):$ANVIL_PID_FILE" \
    "Go API (port $API_PORT):$API_PID_FILE" \
    "Frontend (port $FRONTEND_PORT):$FRONTEND_PID_FILE"; do
    label="${entry%%:*}"
    file="${entry#*:}"
    if [[ -f "$file" ]]; then
      pid="$(tr -d '[:space:]' < "$file" || true)"
      if pid_alive "$pid"; then
        printf '%-28s RUNNING (PID %s)\n' "$label" "$pid"
      else
        printf '%-28s STOPPED (stale PID file)\n' "$label"
      fi
    else
      printf '%-28s STOPPED\n' "$label"
    fi
  done
}

ACTION="start"
RESTART_FLAG="${ANVIL_RESTART:-0}"
SEED_FLAG="${VYPER_AUTO_SEED:-1}"
for arg in "$@"; do
  case "$arg" in
    --stop)
      ACTION="stop"
      ;;
    --restart)
      RESTART_FLAG="1"
      ;;
    --status)
      ACTION="status"
      ;;
    --no-seed)
      SEED_FLAG="0"
      ;;
    *)
      echo "Usage: $0 [--stop|--restart|--status|--no-seed]" >&2
      exit 1
      ;;
  esac
done

case "$ACTION" in
  stop)
    stop_all
    exit 0
    ;;
  status)
    show_status
    exit 0
    ;;
esac

echo "[1/5] Compiling Vyper contracts..."
"$PYTHON_BIN" "$VYPER_DIR/contracts/compile.py"

echo "[2/5] Stopping any previous Vyper API / Frontend processes..."
stop_pid_file "$FRONTEND_PID_FILE" "Vyper Frontend (port $FRONTEND_PORT)"
stop_pid_file "$API_PID_FILE" "Vyper Go API (port $API_PORT)"

echo "[3/5] Starting local Anvil on port $ANVIL_PORT..."
if [[ "$RESTART_FLAG" == "1" ]]; then
  ANVIL_RESTART=1 "$SCRIPT_DIR/start-anvil-vyper.sh"
  rm -f "$DATA_DIR/market-history.json" "$DATA_DIR/market-schedules.json" "$DATA_DIR/anvil-order-state.json"
else
  "$SCRIPT_DIR/start-anvil-vyper.sh"
fi

echo "[4/5] Deploying Vyper contracts to http://127.0.0.1:${ANVIL_PORT}..."
# Clear stale local API persistence so schedules/history match the fresh deployment.
rm -f "$DATA_DIR/market-history.json" "$DATA_DIR/market-schedules.json" "$DATA_DIR/anvil-order-state.json"
ANVIL_RPC_URL="http://127.0.0.1:${ANVIL_PORT}" \
  "$PYTHON_BIN" "$SCRIPT_DIR/deploy-vyper-anvil.py"

echo "[5/5] Starting Go API (port $API_PORT) and Frontend (port $FRONTEND_PORT)..."
nohup "$SCRIPT_DIR/run-api-vyper.sh" </dev/null > "$API_LOG" 2>&1 &
API_PID=$!
printf '%s\n' "$API_PID" > "$API_PID_FILE"

API_READY=0
for _ in $(seq 1 90); do
  if ! pid_alive "$API_PID"; then
    echo "Go API exited unexpectedly. Tail of $API_LOG:" >&2
    tail -n 40 "$API_LOG" >&2 || true
    rm -f "$API_PID_FILE"
    exit 1
  fi
  if curl -fsS "http://127.0.0.1:${API_PORT}/healthz" >/dev/null 2>&1; then
    API_READY=1
    break
  fi
  sleep 0.5
done

if (( ! API_READY )); then
  echo "Timed out waiting for Go API on http://127.0.0.1:${API_PORT}/healthz" >&2
  tail -n 40 "$API_LOG" >&2 || true
  exit 1
fi

nohup "$SCRIPT_DIR/run-frontend-vyper.sh" </dev/null > "$FRONTEND_LOG" 2>&1 &
FRONTEND_PID=$!
printf '%s\n' "$FRONTEND_PID" > "$FRONTEND_PID_FILE"

FE_READY=0
for _ in $(seq 1 20); do
  if ! pid_alive "$FRONTEND_PID"; then
    echo "Frontend server exited unexpectedly. Tail of $FRONTEND_LOG:" >&2
    tail -n 30 "$FRONTEND_LOG" >&2 || true
    rm -f "$FRONTEND_PID_FILE"
    exit 1
  fi
  if curl -fsS "http://127.0.0.1:${FRONTEND_PORT}/" >/dev/null 2>&1; then
    FE_READY=1
    break
  fi
  sleep 0.25
done

if (( ! FE_READY )); then
  echo "Timed out waiting for Frontend on http://127.0.0.1:${FRONTEND_PORT}/" >&2
  tail -n 30 "$FRONTEND_LOG" >&2 || true
  exit 1
fi

if [[ "$SEED_FLAG" == "1" && -f "$SCRIPT_DIR/seed-demo-data.py" ]]; then
  echo "[6/6] Seeding live CLOB orderbooks and demo trades..."
  # Wait up to 20s for at least one OPEN market before seeding.
  for _ in $(seq 1 20); do
    if curl -fsS "http://127.0.0.1:${API_PORT}/api/v1/markets" 2>/dev/null | grep -q '"status":"OPEN"'; then
      break
    fi
    sleep 1
  done
  ANVIL_RPC_URL="http://127.0.0.1:${ANVIL_PORT}" \
  API_URL="http://127.0.0.1:${API_PORT}" \
    "$PYTHON_BIN" "$SCRIPT_DIR/seed-demo-data.py" || echo "Warning: initial demo seeding skipped/partial."
fi

ANVIL_PID="$(tr -d '[:space:]' < "$ANVIL_PID_FILE" 2>/dev/null || echo 'external')"

cat <<EOF

============================================================
 MindBet Prediction Market (Vyper Stack) is RUNNING
============================================================
  Frontend Home   : http://localhost:${FRONTEND_PORT}/
  Frontend Market : http://localhost:${FRONTEND_PORT}/market.html
  Frontend Admin  : http://localhost:${FRONTEND_PORT}/admin.html
  Go API          : http://localhost:${API_PORT} (health: /healthz)
  Anvil RPC       : http://127.0.0.1:${ANVIL_PORT} (chainId=31337)
  Manifest        : ${VYPER_DIR}/deployments/anvil-vyper-chainlink.json

  PIDs:
    Anvil         : ${ANVIL_PID}
    Go API        : ${API_PID}
    Frontend      : ${FRONTEND_PID}

  Logs:
    Anvil         : ${DATA_DIR}/anvil-${ANVIL_PORT}.log
    Go API        : ${API_LOG}
    Frontend      : ${FRONTEND_LOG}

  Stop stack:
    ${SCRIPT_DIR}/run-all-vyper.sh --stop
============================================================
EOF
