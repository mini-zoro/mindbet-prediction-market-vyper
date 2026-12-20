<div align="center">

# MindBet Prediction Market — Vyper Edition

**100% ABI-Compatible Vyper `0.4.3` Smart Contract Suite for Binary Crypto & Equities Prediction Markets**

[![Vyper 0.4.3](https://img.shields.io/badge/Vyper-0.4.3-2E7D32?style=for-the-badge&logo=python&logoColor=white)](https://vyperlang.org/)
[![Anvil Chain 31337](https://img.shields.io/badge/Anvil-Chain%2031337-F59E0B?style=for-the-badge&logo=ethereum&logoColor=white)](https://book.getfoundry.sh/anvil/)
[![Oracle Chainlink Feed](https://img.shields.io/badge/Oracle-Chainlink%20Feed-375BD2?style=for-the-badge&logo=chainlink&logoColor=white)](https://chain.link/)
[![Unit Tests](https://img.shields.io/badge/Pytest-66%20Passed-16A34A?style=for-the-badge&logo=pytest&logoColor=white)](#-testing--verification--测试与验收)
[![E2E Verified](https://img.shields.io/badge/E2E-7%2F7%20Passed-0EA5E9?style=for-the-badge)](#-testing--verification--测试与验收)

*Full Vyper rewrite of the MindBet on-chain prediction market protocol — Gnosis Conditional Tokens (ERC-1155), Market Lifecycle Registry, Non-Custodial EIP-712 CLOB Exchange (v3), and Chainlink Historical Price Oracle — running locally on Anvil in `chainlink-feed` mode.*

</div>

---

## 🎬 Product Demo Video / 产品演示视频

<div align="center">

[![Watch MindBet Prediction Market Promo Video (1080p HD)](./assets/mindbet-promo-poster.png)](https://github.com/mini-zoro/mindbet-prediction-market-vyper/blob/main/assets/mindbet-promo.mp4)

<p>
  <a href="https://github.com/mini-zoro/mindbet-prediction-market-vyper/blob/main/assets/mindbet-promo.mp4">
    <strong>▶ Watch Full 1080p Demo Video (35s · MP4)</strong>
  </a>
  &nbsp;·&nbsp;
  <a href="https://github.com/mini-zoro/mindbet-prediction-market-vyper/raw/main/assets/mindbet-promo.mp4">
    <strong>⬇ Direct Video Stream / Download</strong>
  </a>
</p>

</div>

<details>
<summary>Local Markdown Inline Player / 本地 Markdown 内联播放器</summary>

<video src="./assets/mindbet-promo.mp4" poster="./assets/mindbet-promo-poster.png" controls width="100%"></video>

</details>

---

## ✨ Key Highlights / 核心特性

- **100% Pure Vyper `0.4.3` Contract Stack**: Rewrites every Solidity contract — including Gnosis-style binary `ConditionalTokens` (ERC-1155), `MarketFactory`, `MarketController`, `BinaryCLOBExchange` (v3), `ChainlinkHistoricalPriceOracle`, `LocalTwapAggregatorV3`, and `UniswapV3TwapOracle` (complete with `TickMath` & 512-bit `FullMath.mulDiv`).
- **Drop-In ABI & Event Compatibility**: Exact parity on function selectors (including all frontend `chain-wallet.js` selectors such as `0x77decc58`, `0x72ce4275`, `0x9e7212ad`, `0x01b7037c`), struct tuple layouts, EIP-712 `MindBet Binary CLOB` domain/order hashes, and indexed event topics (including `OrdersMatched` `0x1abe3c2b...`), so the existing Go CLOB backend and web frontend work without changing a single line of business logic.
- **Chainlink-Feed Settlement Mode (`SETTLEMENT_ORACLE_MODE=chainlink-feed`)**:
  - Publisher-restricted `LocalTwapAggregatorV3` feeds for **BTC, ETH, AAPL, NVDA, XAU** bridged from live market providers.
  - Bounded binary search historical oracle (`ChainlinkHistoricalPriceOracle`) with missing-round gap probing, staleness enforcement, decimal normalization to `1e18`, and L2 sequencer uptime + grace-period checks.
- **Isolated Local Anvil Runtime**: Runs pure local Anvil (`chainId=31337`, `--block-time 1`) on dedicated ports (`28545` / `18188` / `13400`) with zero Base RPC dependency and zero port collision with the original Solidity stack (`18545` / `8188` / `3400`).
- **Thoroughly Verified**: **66/66** pytest unit & ABI compatibility tests + **7/7** live end-to-end trading, fee accounting, and frontend integration checks.

---

## 🏗 System Architecture / 系统架构

```mermaid
flowchart LR
    UI["Web Frontend (:13400)<br/>Injected Vyper API & RPC"] --> API["Go CLOB & Lifecycle API (:18188)<br/>MARKET_MODE=anvil-base-fork<br/>SETTLEMENT_ORACLE_MODE=chainlink-feed"]
    UI -->|EIP-712 Sign & Wallet Tx| ANVIL

    subgraph ANVIL["Local Anvil Chain 31337 (:28545 · 1s block-time) — Pure Vyper 0.4.3"]
        direction TB
        FEEDS["LocalTwapAggregatorV3 x5<br/>(BTC / ETH / AAPL / NVDA / XAU)"] --> CL["ChainlinkHistoricalPriceOracle x5<br/>+ Sequencer Uptime Check"]
        CL --> CTRL["MarketController.vy<br/>(open / settle / voidMarket)"]
        CTRL --> FACT["MarketFactory.vy<br/>(Market Registry v2)"]
        FACT --> CTF["ConditionalTokens.vy<br/>(ERC-1155 Split / Merge / Redeem)"]
        EX["BinaryCLOBExchange.vy<br/>(EIP-712 Matching v3 · 200 bps Fee)"] --> FACT
        EX --> CTF
        EX --> USDC["MockERC20.vy<br/>(Test USDC · 6 decimals)"]
    end

    API -->|Publish Live Prices| FEEDS
    API -->|Create / Open / Settle| CTRL
    API -->|Relay Matched EIP-712 Orders| EX
```

---

## 📋 Solidity → Vyper Contract Mapping / 合约映射表

| Solidity Original | Vyper `0.4.3` Rewrite | Init Size | Role / 职责 |
|---|---|---:|---|
| `ConditionalTokens` (CTF 0.5.17) | [`contracts/src/ConditionalTokens.vy`](./contracts/src/ConditionalTokens.vy) | 6,441 B | Binary ERC-1155 outcome positions: prepare, split, merge, report, redeem |
| `MockERC20.sol` | [`contracts/src/MockERC20.vy`](./contracts/src/MockERC20.vy) | 1,664 B | 6-decimal test USDC collateral with faucet `mint` & unlimited allowance |
| `MarketFactory.sol` | [`contracts/src/MarketFactory.vy`](./contracts/src/MarketFactory.vy) | 4,510 B | Immutable market registry (`lifecycleVersion() == 2`) & CTF condition wiring |
| `MarketController.sol` | [`contracts/src/MarketController.vy`](./contracts/src/MarketController.vy) | 3,219 B | Permissionless `open` / `settle` keeper & admin `voidMarket` recovery |
| `BinaryCLOBExchange.sol` | [`contracts/src/BinaryCLOBExchange.vy`](./contracts/src/BinaryCLOBExchange.vy) | 7,108 B | Non-custodial EIP-712 settlement v3 (`matchOrders`, `matchOrdersAtPrice`, 200 bps taker fee) |
| `LocalTwapAggregatorV3.sol` | [`contracts/src/LocalTwapAggregatorV3.vy`](./contracts/src/LocalTwapAggregatorV3.vy) | 1,724 B | Publisher-restricted Chainlink `AggregatorV3Interface` feed (strictly monotonic timestamps) |
| `ChainlinkHistoricalPriceOracle.sol` | [`contracts/src/ChainlinkHistoricalPriceOracle.vy`](./contracts/src/ChainlinkHistoricalPriceOracle.vy) | 6,422 B | Bounded binary search round lookup, gap probing, sequencer uptime & staleness checks |
| `UniswapV3TwapOracle.sol` | [`contracts/src/UniswapV3TwapOracle.vy`](./contracts/src/UniswapV3TwapOracle.vy) | 4,940 B | Geometric TWAP oracle with full `TickMath` & 512-bit `FullMath.mulDiv` |
| `MockAggregatorV3.sol` | [`contracts/src/mocks/MockAggregatorV3.vy`](./contracts/src/mocks/MockAggregatorV3.vy) | 1,135 B | Local sequencer uptime feed & Chainlink unit test mock |
| `MockUniswapV3Pool.sol` | [`contracts/src/mocks/MockUniswapV3Pool.vy`](./contracts/src/mocks/MockUniswapV3Pool.vy) | 1,312 B | Uniswap V3 pool mock (`token0`, `token1`, `observe`) |
| `MockHistoricalOracle.sol` | [`contracts/src/mocks/MockHistoricalOracle.vy`](./contracts/src/mocks/MockHistoricalOracle.vy) | 654 B | Historical price oracle test fixture |
| `MockMarketRegistry.sol` | [`contracts/src/mocks/MockMarketRegistry.vy`](./contracts/src/mocks/MockMarketRegistry.vy) | 725 B | Trade-config registry test fixture |

---

## 📁 Directory Layout / 目录结构

```text
vyper-version/
├── assets/
│   ├── mindbet-promo.mp4               # 1080p HD product demo video
│   └── mindbet-promo-poster.png        # Video cover thumbnail
├── contracts/
│   ├── compile.py                      # Compiles all .vy -> contracts/build/*.json
│   └── src/
│       ├── ConditionalTokens.vy
│       ├── MockERC20.vy
│       ├── MarketFactory.vy
│       ├── MarketController.vy
│       ├── BinaryCLOBExchange.vy
│       ├── LocalTwapAggregatorV3.vy
│       ├── ChainlinkHistoricalPriceOracle.vy
│       ├── UniswapV3TwapOracle.vy
│       └── mocks/
├── scripts/
│   ├── start-anvil-vyper.sh            # Local Anvil (chainId=31337, --block-time 1)
│   ├── deploy-vyper-anvil.py           # Deploys 20 Vyper contract instances & seeds 25h rounds
│   ├── run-api-vyper.sh                # Starts Go API in anvil-base-fork + chainlink-feed mode
│   ├── serve-frontend-vyper.py         # Serves frontend with injected Vyper API & RPC globals
│   ├── run-frontend-vyper.sh           # Frontend launcher wrapper
│   ├── run-all-vyper.sh                # One-command full stack launcher (--status/--restart/--stop)
│   └── test-vyper-e2e.py               # Live 7-step end-to-end acceptance suite
├── tests/
│   ├── conftest.py                     # Ephemeral Anvil + snapshot/revert pytest harness
│   ├── test_abi_compat.py              # Offline ABI, selector & event topic verification (15 tests)
│   ├── test_ctf_and_token.py           # MockERC20 & ConditionalTokens unit tests (10 tests)
│   ├── test_exchange.py                # BinaryCLOBExchange EIP-712 & fee tests (15 tests)
│   ├── test_market_lifecycle.py        # Factory + Controller + Chainlink lifecycle tests (8 tests)
│   └── test_oracles.py                 # Chainlink, LocalTwap & UniswapV3 oracle tests (18 tests)
├── requirements.txt
└── README.md
```

---

## 🔌 Dedicated Ports / 隔离端口配置

| Service | Solidity Default | Vyper Default | Env Override |
|---|---:|---:|---|
| Local Anvil RPC (`chainId=31337`) | `18545` | **`28545`** | `VYPER_ANVIL_PORT` |
| Go API Server | `8188` | **`18188`** | `VYPER_API_PORT` |
| Frontend Web UI | `3400` | **`13400`** | `VYPER_FRONTEND_PORT` |

---

## 🚀 Quick Start / 快速启动

### Prerequisites / 环境准备

- Python `3.12+`, [Foundry](https://book.getfoundry.sh/) (`anvil`, `cast`), Go `1.22+` (for running the Go CLOB API)

```bash
# Create virtual environment and install Vyper 0.4.3 toolchain
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### One-Command Full Stack Launch / 一键启动全栈服务

> When placed inside the main MindBet workspace (`vyper-version/` alongside `api/`, `frontend/`, `config/`):

```bash
./scripts/run-all-vyper.sh
```

Access URLs / 访问入口:
- **Markets Home**: `http://localhost:13400/`
- **Market Trading Workspace**: `http://localhost:13400/market.html`
- **Admin Dashboard**: `http://localhost:13400/admin.html`
- **Go API Health**: `http://localhost:18188/healthz`
- **Local Anvil RPC**: `http://127.0.0.1:28545`

Manage running processes / 进程管理:

```bash
./scripts/run-all-vyper.sh --status   # Check Anvil / API / Frontend status
./scripts/run-all-vyper.sh --restart  # Clean restart with fresh chain & deployment
./scripts/run-all-vyper.sh --stop     # Stop only Vyper services
```

### Step-by-Step Commands / 分步运行

```bash
# 1. Compile all 12 Vyper contracts -> contracts/build/*.json
.venv/bin/python contracts/compile.py --clean

# 2. Start local Anvil on port 28545 (chainId=31337, 1s block time)
./scripts/start-anvil-vyper.sh

# 3. Deploy all Vyper contracts + 5 Chainlink feeds/oracles & seed 25h historical rounds
.venv/bin/python scripts/deploy-vyper-anvil.py

# 4. Run Go API on port 18188 (MARKET_MODE=anvil-base-fork, SETTLEMENT_ORACLE_MODE=chainlink-feed)
./scripts/run-api-vyper.sh

# 5. Serve Frontend on port 13400 (separate terminal)
./scripts/run-frontend-vyper.sh
```

---

## ✅ Testing & Verification / 测试与验收

### 1. Contract Compilation & Unit Tests (`66 passed`)

```bash
# Clean compile all 12 Vyper contracts
.venv/bin/python contracts/compile.py --clean

# Run offline ABI compatibility + full Anvil pytest suite
.venv/bin/pytest tests -v
```

| Test Suite | Coverage | Result |
|---|---|---|
| `tests/test_abi_compat.py` | Go API (`relayer.go`, `market_runtime.go`, `indexer.go`, `local_twap_feed.go`, `admin.go`) & frontend `chain-wallet.js` selectors | **15 passed** |
| `tests/test_ctf_and_token.py` | `MockERC20` & `ConditionalTokens` split / merge / transfer / payout / redeem (YES, NO, INVALID) | **10 passed** |
| `tests/test_exchange.py` | EIP-712 `hashOrder`, low-`s` verification, 200 bps taker fees (USDC & shares), fractional fills, multi-level maker price, pre-open & cancel | **15 passed** |
| `tests/test_market_lifecycle.py` | `MarketFactory` + `MarketController` + live `LocalTwapAggregatorV3` / `ChainlinkHistoricalPriceOracle` open, settle, void & redeem | **8 passed** |
| `tests/test_oracles.py` | Bounded binary search (360+ rounds), gap probing, sequencer down/grace period, decimal scaling, `UniswapV3TwapOracle` TickMath/FullMath | **18 passed** |

### 2. Live End-to-End Acceptance (`7/7 PASS`)

With the full stack running via `./scripts/run-all-vyper.sh`:

```bash
.venv/bin/python scripts/test-vyper-e2e.py
```

Verifies live on chain `31337`:
1. Anvil RPC readiness (`eth_chainId == 31337`)
2. Go API `/healthz` (`mode=anvil-base-fork`, `contractsLive=true`, active markets)
3. `/api/v1/config` (`settlementOracle.mode=chainlink-feed`, `settlementVersion() == 3`, live bytecode on all 17 deployed contracts)
4. All 5 `LocalTwapAggregatorV3` feeds publishing monotonic rounds (BTC, ETH, AAPL, NVDA, XAU)
5. Active `OPEN` BTC 5m market with persisted Chainlink `openingPriceE18`, `openingObservedAt`, and `openingRoundId`
6. Full EIP-712 CLOB trading cycle: protected MARKET IOC guard (`409`), fractional `0.125`-share fill with exact 200 bps fee accounting (`+122,500` buyer / `-125,000` seller / `+2,500` feeCollector), and multi-level maker-price sell (`48¢` & `45¢`) matching `OrdersMatched` event logs
7. Frontend HTTP server injecting Vyper API & Anvil RPC globals

---

## 📄 License

MIT
