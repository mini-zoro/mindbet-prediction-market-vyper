#!/usr/bin/env python3
"""Deploy all compiled MindBet Vyper contracts to local Anvil and write manifest.

Targets pure local Anvil (`chainId == 31337`, default `http://127.0.0.1:28545`)
in `anvil-base-fork` + `chainlink-feed` mode and writes
`vyper-version/deployments/anvil-vyper-chainlink.json`.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from eth_account import Account
from web3 import Web3
from web3.types import TxReceipt


VYPER_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = VYPER_DIR / "contracts" / "build"
DEPLOYMENTS_DIR = VYPER_DIR / "deployments"
DEFAULT_MANIFEST = DEPLOYMENTS_DIR / "anvil-vyper-chainlink.json"

# Standard Anvil deterministic test accounts (never used on public networks).
DEFAULT_DEPLOY_KEY = (
    "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
)
ANVIL_ACCOUNT_0 = Web3.to_checksum_address("0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
ANVIL_ACCOUNT_1 = Web3.to_checksum_address("0x70997970C51812dc3A010C7d01b50e0d17dc79C8")

# Symbolic Base mainnet base-asset token addresses for mock Uniswap V3 pool metadata.
BASE_CBBTC = Web3.to_checksum_address("0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf")
BASE_WETH = Web3.to_checksum_address("0x4200000000000000000000000000000000000006")

MINT_USDC_AMOUNT = 10_000_000 * 10**6  # 10,000,000 USDC (6 decimals)
SEQUENCER_GRACE_PERIOD = 3600
MAX_SEARCH_ROUNDS = 64
MIN_TWAP_WINDOW = 60
MAX_TWAP_WINDOW = 86400

# Initial historical Chainlink rounds (8 decimals) seeded at now-600 and now-300.
INITIAL_FEED_PRICES_E8: dict[str, int] = {
    "btc": 95_000 * 10**8,
    "eth": 3_300 * 10**8,
    "aapl": 230 * 10**8,
    "nvidia": 140 * 10**8,
    "xau": 2_650 * 10**8,
}


def normalize_private_key(raw: str) -> str:
    key = raw.strip()
    if not key.startswith("0x"):
        key = "0x" + key
    return key


def assert_local_rpc(rpc_url: str) -> None:
    parsed = urlparse(rpc_url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise RuntimeError(
            f"Refusing Vyper local deployment to non-local RPC URL: {rpc_url}"
        )


def load_artifact(name: str) -> dict[str, Any]:
    path = BUILD_DIR / f"{name}.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"Missing compiled artifact {path}. Run `contracts/compile.py` first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


class AnvilDeployer:
    """Signs, submits, and mines contract deployment/setup transactions cleanly."""

    def __init__(self, w3: Web3, chain_id: int) -> None:
        self.w3 = w3
        self.chain_id = chain_id
        self.nonces: dict[str, int] = {}
        self.automine = self._get_automine()

    def _get_automine(self) -> bool:
        try:
            resp = self.w3.provider.make_request("anvil_getAutomine", [])
            if isinstance(resp, dict) and "result" in resp:
                return bool(resp["result"])
        except Exception:  # noqa: BLE001
            pass
        return False

    def _next_nonce(self, address: str) -> int:
        if address not in self.nonces:
            self.nonces[address] = self.w3.eth.get_transaction_count(address, "pending")
        nonce = self.nonces[address]
        self.nonces[address] = nonce + 1
        return nonce

    def _gas_params(self) -> dict[str, int]:
        gas_price = self.w3.eth.gas_price
        return {"gasPrice": max(gas_price, 1_000_000_000)}

    def submit_deploy(
        self,
        signer: Account,
        contract_name: str,
        *ctor_args: Any,
        gas_limit: int = 8_000_000,
    ) -> tuple[str, dict[str, Any]]:
        artifact = load_artifact(contract_name)
        contract_cls = self.w3.eth.contract(
            abi=artifact["abi"],
            bytecode=artifact["bytecode"],
        )
        tx = contract_cls.constructor(*ctor_args).build_transaction(
            {
                "from": signer.address,
                "nonce": self._next_nonce(signer.address),
                "chainId": self.chain_id,
                "gas": gas_limit,
                **self._gas_params(),
            }
        )
        signed = signer.sign_transaction(tx)
        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        return tx_hash.hex(), artifact

    def submit_call(
        self,
        signer: Account,
        contract: Any,
        fn_name: str,
        *args: Any,
        gas_limit: int = 1_000_000,
    ) -> str:
        fn = getattr(contract.functions, fn_name)(*args)
        tx = fn.build_transaction(
            {
                "from": signer.address,
                "nonce": self._next_nonce(signer.address),
                "chainId": self.chain_id,
                "gas": gas_limit,
                **self._gas_params(),
            }
        )
        signed = signer.sign_transaction(tx)
        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        return tx_hash.hex()

    def mine_stage(self, tx_hashes: list[str]) -> list[TxReceipt]:
        """Mine a block (if automine is off) and wait for all receipts in the stage."""
        if not self.automine:
            # Keep block timestamp aligned with wall clock when possible without
            # pushing chain time significantly ahead of host time.
            latest_ts = int(self.w3.eth.get_block("latest")["timestamp"])
            host_now = int(time.time())
            if host_now > latest_ts:
                try:
                    self.w3.provider.make_request(
                        "evm_setNextBlockTimestamp", [host_now]
                    )
                except Exception:  # noqa: BLE001
                    pass
            self.w3.provider.make_request("evm_mine", [])

        receipts: list[TxReceipt] = []
        for tx_hash in tx_hashes:
            receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
            if receipt["status"] != 1:
                raise RuntimeError(f"Transaction reverted: {tx_hash}")
            receipts.append(receipt)
        return receipts


def write_manifest_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f".json.tmp-{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def main() -> int:
    anvil_port = os.environ.get("VYPER_ANVIL_PORT", "28545")
    rpc_url = os.environ.get("ANVIL_RPC_URL", f"http://127.0.0.1:{anvil_port}")
    manifest_path = Path(
        os.environ.get("DEPLOYMENT_MANIFEST", str(DEFAULT_MANIFEST))
    ).resolve()

    assert_local_rpc(rpc_url)

    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
    if not w3.is_connected():
        raise RuntimeError(f"Cannot connect to local Anvil RPC at {rpc_url}")

    chain_id = w3.eth.chain_id
    if chain_id != 31337:
        raise RuntimeError(
            f"Refusing deployment: expected local Anvil chainId 31337, got {chain_id}"
        )

    deploy_key = normalize_private_key(
        os.environ.get("DEPLOY_PRIVATE_KEY", DEFAULT_DEPLOY_KEY)
    )
    relayer_key = normalize_private_key(
        os.environ.get("RELAYER_PRIVATE_KEY", deploy_key)
    )
    deployer = Account.from_key(deploy_key)
    publisher = Account.from_key(relayer_key)

    runner = AnvilDeployer(w3, chain_id)
    print(f"Deploying MindBet Vyper contracts to {rpc_url} (chainId={chain_id})")
    print(f"Deployer : {deployer.address}")
    print(f"Publisher: {publisher.address}")

    # ------------------------------------------------------------------
    # Stage 1: Independent base contracts (1 block)
    # ------------------------------------------------------------------
    s1_items: list[tuple[str, str, dict[str, Any]]] = []
    for key, name, args in [
        ("conditionalTokens", "ConditionalTokens", ()),
        ("collateral", "MockERC20", ("Anvil Vyper Test USDC", "USDC", 6)),
        ("sequencerUptimeFeed", "MockAggregatorV3", (0, "Local Anvil Sequencer Uptime")),
        ("btcLocalTwapFeed", "LocalTwapAggregatorV3", (publisher.address,)),
        ("ethLocalTwapFeed", "LocalTwapAggregatorV3", (publisher.address,)),
        ("aaplLocalTwapFeed", "LocalTwapAggregatorV3", (publisher.address,)),
        ("nvidiaLocalTwapFeed", "LocalTwapAggregatorV3", (publisher.address,)),
        ("xauLocalTwapFeed", "LocalTwapAggregatorV3", (publisher.address,)),
    ]:
        tx_hash, artifact = runner.submit_deploy(deployer, name, *args)
        s1_items.append((key, tx_hash, artifact))

    s1_receipts = runner.mine_stage([item[1] for item in s1_items])
    deployed: dict[str, str] = {}
    contracts: dict[str, Any] = {}
    for (key, _, artifact), receipt in zip(s1_items, s1_receipts):
        addr = Web3.to_checksum_address(receipt["contractAddress"])
        deployed[key] = addr
        contracts[key] = w3.eth.contract(address=addr, abi=artifact["abi"])

    # Deploy mock Uniswap V3 pools with real collateral address as token1.
    s1b_items: list[tuple[str, str, dict[str, Any]]] = []
    for key, token0, token1 in [
        ("btcUsdcPool", BASE_CBBTC, deployed["collateral"]),
        ("ethUsdcPool", BASE_WETH, deployed["collateral"]),
    ]:
        tx_hash, artifact = runner.submit_deploy(
            deployer, "MockUniswapV3Pool", token0, token1
        )
        s1b_items.append((key, tx_hash, artifact))
    s1b_receipts = runner.mine_stage([item[1] for item in s1b_items])
    for (key, _, artifact), receipt in zip(s1b_items, s1b_receipts):
        addr = Web3.to_checksum_address(receipt["contractAddress"])
        deployed[key] = addr
        contracts[key] = w3.eth.contract(address=addr, abi=artifact["abi"])

    # Record indexStartBlock right before deploying MarketFactory (guaranteed >= 1).
    index_start_block = w3.eth.block_number
    if index_start_block < 1:
        raise RuntimeError(
            f"Expected block number >= 1 before MarketFactory deploy, got {index_start_block}"
        )

    # ------------------------------------------------------------------
    # Stage 2: MarketFactory, Oracles, Sequencer setup, USDC mints, Historical Seed Rounds
    # ------------------------------------------------------------------
    latest_ts = int(w3.eth.get_block("latest")["timestamp"])
    # Build strictly increasing historical timestamps covering the past 25 hours
    # on UTC hour boundaries (including Beijing 00:00 daily boundaries), plus
    # recent 15m / 10m / 5m points so every 5m/15m/1h/1d market has a fresh
    # Chainlink round while live API updates at `now` stay strictly monotonic.
    current_hour = (latest_ts // 3600) * 3600
    candidate_ts = [current_hour - h * 3600 for h in range(25, -1, -1)]
    candidate_ts.extend([latest_ts - 900, latest_ts - 600, latest_ts - 300])
    seed_timestamps = sorted({ts for ts in candidate_ts if 1 <= ts < latest_ts - 5})
    if not seed_timestamps:
        seed_timestamps = [max(1, latest_ts - 10)]

    s2_deploys: list[tuple[str, str, dict[str, Any]]] = []
    for key, name, args in [
        (
            "factory",
            "MarketFactory",
            (deployed["conditionalTokens"], deployed["collateral"]),
        ),
        (
            "btcOracle",
            "UniswapV3TwapOracle",
            (
                deployed["btcUsdcPool"],
                True,
                8,
                6,
                MIN_TWAP_WINDOW,
                MAX_TWAP_WINDOW,
            ),
        ),
        (
            "ethOracle",
            "UniswapV3TwapOracle",
            (
                deployed["ethUsdcPool"],
                True,
                18,
                6,
                MIN_TWAP_WINDOW,
                MAX_TWAP_WINDOW,
            ),
        ),
        (
            "btcChainlinkOracle",
            "ChainlinkHistoricalPriceOracle",
            (
                deployed["btcLocalTwapFeed"],
                deployed["sequencerUptimeFeed"],
                SEQUENCER_GRACE_PERIOD,
                MAX_SEARCH_ROUNDS,
            ),
        ),
        (
            "ethChainlinkOracle",
            "ChainlinkHistoricalPriceOracle",
            (
                deployed["ethLocalTwapFeed"],
                deployed["sequencerUptimeFeed"],
                SEQUENCER_GRACE_PERIOD,
                MAX_SEARCH_ROUNDS,
            ),
        ),
        (
            "aaplChainlinkOracle",
            "ChainlinkHistoricalPriceOracle",
            (
                deployed["aaplLocalTwapFeed"],
                deployed["sequencerUptimeFeed"],
                SEQUENCER_GRACE_PERIOD,
                MAX_SEARCH_ROUNDS,
            ),
        ),
        (
            "nvidiaChainlinkOracle",
            "ChainlinkHistoricalPriceOracle",
            (
                deployed["nvidiaLocalTwapFeed"],
                deployed["sequencerUptimeFeed"],
                SEQUENCER_GRACE_PERIOD,
                MAX_SEARCH_ROUNDS,
            ),
        ),
        (
            "xauChainlinkOracle",
            "ChainlinkHistoricalPriceOracle",
            (
                deployed["xauLocalTwapFeed"],
                deployed["sequencerUptimeFeed"],
                SEQUENCER_GRACE_PERIOD,
                MAX_SEARCH_ROUNDS,
            ),
        ),
    ]:
        tx_hash, artifact = runner.submit_deploy(deployer, name, *args)
        s2_deploys.append((key, tx_hash, artifact))

    s2_calls: list[str] = []
    mint_recipients = list(
        dict.fromkeys([ANVIL_ACCOUNT_0, ANVIL_ACCOUNT_1, deployer.address, publisher.address])
    )
    for recipient in mint_recipients:
        s2_calls.append(
            runner.submit_call(
                deployer, contracts["collateral"], "mint", recipient, MINT_USDC_AMOUNT
            )
        )

    # Sequencer uptime answer=0 (UP), updatedAt=1 so 3600s grace period is satisfied.
    s2_calls.append(
        runner.submit_call(
            deployer, contracts["sequencerUptimeFeed"], "setRound", 1, 0, 1
        )
    )
    # Seed neutral observations on mock Uniswap pools so observe() returns valid data.
    for pool_key in ("btcUsdcPool", "ethUsdcPool"):
        s2_calls.append(
            runner.submit_call(
                deployer, contracts[pool_key], "setObservation", 0, 0, 1, 1
            )
        )

    s2_all_hashes = [item[1] for item in s2_deploys] + s2_calls
    s2_receipts = runner.mine_stage(s2_all_hashes)
    for (key, _, artifact), receipt in zip(s2_deploys, s2_receipts[: len(s2_deploys)]):
        addr = Web3.to_checksum_address(receipt["contractAddress"])
        deployed[key] = addr
        contracts[key] = w3.eth.contract(address=addr, abi=artifact["abi"])

    # Seed historical rounds in bounded gas chunks (<= 40 txs/block) so large
    # multi-asset backfills never risk exceeding Anvil's 30M block gas limit.
    seed_batch: list[str] = []
    for seed_ts in seed_timestamps[:-1]:
        for asset, price_e8 in INITIAL_FEED_PRICES_E8.items():
            feed_key = f"{asset}LocalTwapFeed"
            seed_batch.append(
                runner.submit_call(
                    publisher, contracts[feed_key], "publish", price_e8, seed_ts
                )
            )
            if len(seed_batch) >= 40:
                runner.mine_stage(seed_batch)
                seed_batch = []
    if seed_batch:
        runner.mine_stage(seed_batch)

    # ------------------------------------------------------------------
    # Stage 3: MarketController, BinaryCLOBExchange, Seed Round 2
    # ------------------------------------------------------------------
    s3_deploys: list[tuple[str, str, dict[str, Any]]] = []
    for key, name, args in [
        (
            "controller",
            "MarketController",
            (deployed["conditionalTokens"], deployed["factory"]),
        ),
        (
            "exchange",
            "BinaryCLOBExchange",
            (
                deployed["collateral"],
                deployed["conditionalTokens"],
                deployed["factory"],
            ),
        ),
    ]:
        tx_hash, artifact = runner.submit_deploy(deployer, name, *args)
        s3_deploys.append((key, tx_hash, artifact))

    s3_calls: list[str] = []
    final_seed_ts = seed_timestamps[-1]
    for asset, price_e8 in INITIAL_FEED_PRICES_E8.items():
        feed_key = f"{asset}LocalTwapFeed"
        s3_calls.append(
            runner.submit_call(
                publisher, contracts[feed_key], "publish", price_e8, final_seed_ts
            )
        )

    s3_receipts = runner.mine_stage([item[1] for item in s3_deploys] + s3_calls)
    for (key, _, artifact), receipt in zip(s3_deploys, s3_receipts[: len(s3_deploys)]):
        addr = Web3.to_checksum_address(receipt["contractAddress"])
        deployed[key] = addr
        contracts[key] = w3.eth.contract(address=addr, abi=artifact["abi"])

    # ------------------------------------------------------------------
    # Stage 4: Wire factory.setController(controller)
    # ------------------------------------------------------------------
    set_ctrl_tx = runner.submit_call(
        deployer, contracts["factory"], "setController", deployed["controller"]
    )
    runner.mine_stage([set_ctrl_tx])

    # Verify bytecode exists at every deployed address.
    for key, addr in deployed.items():
        code = w3.eth.get_code(addr)
        if not code:
            raise RuntimeError(f"Verified bytecode missing for {key} at {addr}")

    manifest = {
        "mode": "anvil-base-fork",
        "chainId": 31337,
        "forkChainId": 8453,
        "forkBlock": 0,
        "indexStartBlock": index_start_block,
        "exchangeSettlementVersion": 3,
        "contracts": {
            "conditionalTokens": deployed["conditionalTokens"],
            "collateral": deployed["collateral"],
            "factory": deployed["factory"],
            "controller": deployed["controller"],
            "exchange": deployed["exchange"],
            "btcOracle": deployed["btcOracle"],
            "ethOracle": deployed["ethOracle"],
            "btcChainlinkOracle": deployed["btcChainlinkOracle"],
            "ethChainlinkOracle": deployed["ethChainlinkOracle"],
            "aaplChainlinkOracle": deployed["aaplChainlinkOracle"],
            "nvidiaChainlinkOracle": deployed["nvidiaChainlinkOracle"],
            "xauChainlinkOracle": deployed["xauChainlinkOracle"],
            "btcLocalTwapFeed": deployed["btcLocalTwapFeed"],
            "ethLocalTwapFeed": deployed["ethLocalTwapFeed"],
            "aaplLocalTwapFeed": deployed["aaplLocalTwapFeed"],
            "nvidiaLocalTwapFeed": deployed["nvidiaLocalTwapFeed"],
            "xauLocalTwapFeed": deployed["xauLocalTwapFeed"],
            "sequencerUptimeFeed": deployed["sequencerUptimeFeed"],
        },
        "pools": {
            "btcUsdc": deployed["btcUsdcPool"],
            "ethUsdc": deployed["ethUsdcPool"],
        },
    }
    write_manifest_atomic(manifest_path, manifest)

    print("\n=== MindBet Vyper Anvil Deployment Summary ===")
    print(f"Manifest           : {manifest_path}")
    print(f"Chain ID           : {chain_id} (forkChainId=8453, forkBlock=0)")
    print(f"indexStartBlock    : {index_start_block}")
    print(f"Latest Block       : {w3.eth.block_number}")
    print(f"Seeded Rounds      : {len(seed_timestamps)} rounds ({seed_timestamps[0]}..{seed_timestamps[-1]})")
    print("Contracts:")
    for key, addr in manifest["contracts"].items():
        print(f"  {key:<22} {addr}")
    print("Pools:")
    for key, addr in manifest["pools"].items():
        print(f"  {key:<22} {addr}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
