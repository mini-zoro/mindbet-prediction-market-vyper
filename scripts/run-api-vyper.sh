#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VYPER_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
ROOT_DIR="$(cd -- "$VYPER_DIR/.." && pwd)"
DATA_DIR="$VYPER_DIR/data"

if ! command -v cast >/dev/null 2>&1 && [[ -d "$HOME/.foundry/bin" ]]; then
  export PATH="$HOME/.foundry/bin:$PATH"
fi

ANVIL_PORT="${VYPER_ANVIL_PORT:-28545}"
API_PORT="${VYPER_API_PORT:-18188}"
RPC_URL="${CHAIN_RPC_URL:-http://127.0.0.1:${ANVIL_PORT}}"
MANIFEST="${DEPLOYMENT_MANIFEST:-$VYPER_DIR/deployments/anvil-vyper-chainlink.json}"

if [[ ! "$RPC_URL" =~ ^http://(127\.0\.0\.1|localhost): ]]; then
  echo "Refusing Vyper API startup: expected a local RPC URL (got $RPC_URL)" >&2
  exit 1
fi

if ! ACTUAL_CHAIN_ID="$(cast chain-id --rpc-url "$RPC_URL" 2>/dev/null)"; then
  echo "Cannot reach Vyper Anvil RPC at $RPC_URL. Start it with scripts/start-anvil-vyper.sh first." >&2
  exit 1
fi
if [[ "$ACTUAL_CHAIN_ID" != "31337" ]]; then
  echo "Refusing Vyper API startup: expected chainId 31337 (got $ACTUAL_CHAIN_ID)" >&2
  exit 1
fi

if [[ ! -f "$MANIFEST" ]]; then
  echo "Missing Vyper deployment manifest: $MANIFEST" >&2
  echo "Run vyper-version/.venv/bin/python vyper-version/scripts/deploy-vyper-anvil.py first." >&2
  exit 1
fi

mkdir -p "$DATA_DIR"

export MARKET_MODE=anvil-base-fork
export SETTLEMENT_ORACLE_MODE=chainlink-feed
export CHAIN_ID=31337
export FORK_CHAIN_ID=8453
export CHAIN_RPC_URL="$RPC_URL"
export DEPLOYMENT_MANIFEST="$MANIFEST"
export MARKET_CONFIG_PATH="${MARKET_CONFIG_PATH:-$ROOT_DIR/config/markets.json}"
export MARKET_HISTORY_PATH="${MARKET_HISTORY_PATH:-$DATA_DIR/market-history.json}"
export MARKET_SCHEDULE_PATH="${MARKET_SCHEDULE_PATH:-$DATA_DIR/market-schedules.json}"
export ANVIL_ORDER_STATE_PATH="${ANVIL_ORDER_STATE_PATH:-$DATA_DIR/anvil-order-state.json}"
export API_LISTEN_ADDR="${API_LISTEN_ADDR:-:${API_PORT}}"
export CHAINLINK_MAX_PRICE_AGE_SECONDS="${CHAINLINK_MAX_PRICE_AGE_SECONDS:-3600}"
export CHAIN_TIME_MAX_SKEW_SECONDS="${CHAIN_TIME_MAX_SKEW_SECONDS:-300}"
# Default Anvil account 0 test key for local development (never logged).
export RELAYER_PRIVATE_KEY="${RELAYER_PRIVATE_KEY:-0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80}"

echo "Starting MindBet Go API (Vyper contracts) on ${API_LISTEN_ADDR}"
echo "  Mode    : ${MARKET_MODE} (${SETTLEMENT_ORACLE_MODE})"
echo "  RPC     : ${CHAIN_RPC_URL} (chainId=${CHAIN_ID})"
echo "  Manifest: ${DEPLOYMENT_MANIFEST}"

cd "$ROOT_DIR/api"
exec go run ./cmd/server "$@"
