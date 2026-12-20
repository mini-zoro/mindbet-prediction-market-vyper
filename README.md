# MindBet Prediction Market — Vyper Edition (Vyper 版)

Complete ABI-compatible Vyper (`0.4.3`) rewrite of the MindBet on-chain prediction market contracts, paired with a standalone local Anvil deployment pipeline, isolated runtime scripts, and zero-duplication frontend server that coexist cleanly alongside the original Solidity stack.

本目录包含 MindBet 预测市场链上合约的完整 Vyper (`0.4.3`) 重写版本（与原 Solidity 合约 ABI/事件完全兼容），以及独立的本地 Anvil 启动、编译、部署、Go API 和前端运行脚本，可与原 Solidity 实例同时运行而互不冲突。

---

## Architecture / 架构概览

```text
vyper-version/
├── contracts/
│   ├── compile.py                  # Vyper compiler pipeline -> contracts/build/*.json
│   ├── src/                        # Core Vyper contracts (ABI-compatible with Go API & Frontend)
│   │   ├── ConditionalTokens.vy
│   │   ├── MockERC20.vy
│   │   ├── MarketFactory.vy
│   │   ├── MarketController.vy
│   │   ├── BinaryCLOBExchange.vy
│   │   ├── LocalTwapAggregatorV3.vy
│   │   ├── ChainlinkHistoricalPriceOracle.vy
│   │   ├── UniswapV3TwapOracle.vy
│   │   └── mocks/
│   │       ├── MockAggregatorV3.vy
│   │       ├── MockUniswapV3Pool.vy
│   │       ├── MockHistoricalOracle.vy
│   │       └── MockMarketRegistry.vy
│   ├── build/                      # Generated JSON artifacts (abi, bytecode, method_identifiers)
│   └── tests/                      # Pytest contract test suite
├── deployments/
│   └── anvil-vyper-chainlink.json  # Generated runtime manifest for Go API
├── data/                           # Isolated PIDs, logs, market history, schedules & order state
└── scripts/
    ├── start-anvil-vyper.sh        # Pure local Anvil (chainId 31337) + wall-clock miner
    ├── deploy-vyper-anvil.py       # Deploys all Vyper contracts, mints USDC, seeds feeds
    ├── run-api-vyper.sh            # Launches ../api in anvil-base-fork + chainlink-feed mode
    ├── serve-frontend-vyper.py     # Serves ../frontend with injected Vyper API & RPC globals
    ├── run-frontend-vyper.sh       # Wrapper for serve-frontend-vyper.py
    └── run-all-vyper.sh            # One-command compile + Anvil + deploy + API + Frontend
```

- **Oracle & Runtime Mode / 预言机与运行模式**: `MARKET_MODE=anvil-base-fork`, `SETTLEMENT_ORACLE_MODE=chainlink-feed`, pure local Anvil (`chainId=31337`, no Base mainnet fork RPC required).
- **Shared Go API & Frontend / 复用后端与前端**: Directly runs `../api` against `vyper-version/deployments/anvil-vyper-chainlink.json` and serves `../frontend` with `window.MIND_BET_API_BASE` and `window.MIND_BET_ANVIL_RPC` injected dynamically into HTML pages.

---

## Contract Mapping / Solidity → Vyper 合约映射

| Solidity Contract | Vyper Contract | Role / 职责 |
|---|---|---|
| `ConditionalTokens` (CTF) | `contracts/src/ConditionalTokens.vy` | ERC-1155 binary outcome token split / merge / redeem |
| `MockERC20.sol` | `contracts/src/MockERC20.vy` | 6-decimal test USDC collateral |
| `MarketFactory.sol` | `contracts/src/MarketFactory.vy` | Market creation, registry, and lifecycle state |
| `MarketController.sol` | `contracts/src/MarketController.vy` | Permissionless open / resolve / cancel transitions |
| `BinaryCLOBExchange.sol` | `contracts/src/BinaryCLOBExchange.vy` | EIP-712 signed order matching & settlement (v3) |
| `LocalTwapAggregatorV3.sol` | `contracts/src/LocalTwapAggregatorV3.vy` | Writable Chainlink AggregatorV3 feed (BTC/ETH/AAPL/NVDA/XAU) |
| `ChainlinkHistoricalPriceOracle.sol` | `contracts/src/ChainlinkHistoricalPriceOracle.vy` | Historical round lookup + sequencer uptime check |
| `UniswapV3TwapOracle.sol` | `contracts/src/UniswapV3TwapOracle.vy` | Uniswap V3 geometric TWAP oracle |
| `MockAggregatorV3.sol` | `contracts/src/mocks/MockAggregatorV3.vy` | Local sequencer uptime feed & test mock |
| `MockUniswapV3Pool.sol` | `contracts/src/mocks/MockUniswapV3Pool.vy` | Mock Uniswap V3 pool with `token0`/`token1`/`observe` |
| `MockHistoricalOracle.sol` | `contracts/src/mocks/MockHistoricalOracle.vy` | Unit test historical oracle mock |
| `MockMarketRegistry.sol` | `contracts/src/mocks/MockMarketRegistry.vy` | Unit test market registry mock |

---

## Dedicated Ports / 默认端口（与 Solidity 版隔离）

| Service | Solidity Default | Vyper Default | Env Override |
|---|---|---|---|
| Local Anvil RPC (`chainId=31337`) | `18545` | `28545` | `VYPER_ANVIL_PORT` |
| Go API Server | `8188` | `18188` | `VYPER_API_PORT` |
| Frontend Web UI | `3400` | `13400` | `VYPER_FRONTEND_PORT` |

---

## Quick Start / 一键启动

### Start the full Vyper stack / 启动完整服务栈

```bash
./vyper-version/scripts/run-all-vyper.sh
```

Access URLs / 访问地址:
- Markets Home: `http://localhost:13400/`
- Market Trading Workspace: `http://localhost:13400/market.html`
- Admin Dashboard (`mindbet` / `mindbet`): `http://localhost:13400/admin.html`
- Go API Health: `http://localhost:18188/healthz`
- Local Anvil RPC: `http://127.0.0.1:28545`

### Status, Restart & Stop / 状态查看、重启与停止

```bash
# Check running Vyper processes
./vyper-version/scripts/run-all-vyper.sh --status

# Restart with a fresh Anvil chain and fresh contract deployment
./vyper-version/scripts/run-all-vyper.sh --restart

# Stop only Vyper processes (leaves original Solidity stack untouched)
./vyper-version/scripts/run-all-vyper.sh --stop
```

---

## Step-by-Step Commands / 分步运行

```bash
# 1. Compile all Vyper contracts -> vyper-version/contracts/build/*.json
./vyper-version/.venv/bin/python vyper-version/contracts/compile.py

# 2. Start pure local Anvil on port 28545 + wall-clock miner
./vyper-version/scripts/start-anvil-vyper.sh

# 3. Deploy all Vyper contracts -> vyper-version/deployments/anvil-vyper-chainlink.json
./vyper-version/.venv/bin/python vyper-version/scripts/deploy-vyper-anvil.py

# 4. Run Go API on port 18188 (foreground)
./vyper-version/scripts/run-api-vyper.sh

# 5. Run Frontend on port 13400 (foreground, separate terminal)
./vyper-version/scripts/run-frontend-vyper.sh
```

---

## Testing / 测试命令

```bash
# Compile contracts
./vyper-version/.venv/bin/python vyper-version/contracts/compile.py

# Run Vyper contract pytest suite
./vyper-version/.venv/bin/pytest vyper-version/contracts/tests -v
```
