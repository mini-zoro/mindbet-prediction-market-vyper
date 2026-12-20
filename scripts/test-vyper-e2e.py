#!/usr/bin/env python3
"""Live End-to-End acceptance test for the Vyper MindBet Prediction Market stack.

Verifies the live Vyper Anvil node, Go API + CLOB relayer, on-chain Vyper
contracts (CTF, MarketFactory, MarketController, BinaryCLOBExchange v3,
LocalTwapAggregatorV3 feeds, ChainlinkHistoricalPriceOracle), and Vyper
frontend HTTP server without relying on external CLI tools (`cast`).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests
from eth_account import Account  # noqa: F401 - available for local key inspection/signing
from web3 import Web3


VYPER_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = VYPER_DIR / "contracts" / "build"

ANVIL_RPC_URL = os.environ.get("ANVIL_RPC_URL", "http://127.0.0.1:28545").rstrip("/")
API_URL = os.environ.get("API_URL", "http://127.0.0.1:18188").rstrip("/")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://127.0.0.1:13400").rstrip("/")

EXPECTED_CHAIN_ID = 31337
ZERO_BYTES32 = b"\x00" * 32
MAX_UINT256 = (1 << 256) - 1
ORDERS_MATCHED_TOPIC = (
    "0x1abe3c2b3a2df972919644a788897501ff27d52a7028d99984bcdf835825b8c0"
)
LOCAL_TWAP_FEED_KEYS = (
    "btcLocalTwapFeed",
    "ethLocalTwapFeed",
    "aaplLocalTwapFeed",
    "nvidiaLocalTwapFeed",
    "xauLocalTwapFeed",
)


def assert_local_url(label: str, url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in (
        "127.0.0.1",
        "localhost",
    ):
        raise RuntimeError(f"{label} must target localhost/127.0.0.1 (got {url})")


def load_abi(contract_name: str) -> list[dict[str, Any]]:
    path = BUILD_DIR / f"{contract_name}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Missing compiled Vyper artifact: {path}")
    return json.loads(path.read_text(encoding="utf-8"))["abi"]


def api_request(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    allow_status: tuple[int, ...] = (200, 201),
    timeout: float = 30.0,
) -> tuple[int, Any]:
    url = f"{API_URL}{path}"
    resp = requests.request(method, url, json=json_body, timeout=timeout)
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        payload = resp.text
    if resp.status_code not in allow_status:
        err = payload.get("error", payload) if isinstance(payload, dict) else payload
        raise RuntimeError(f"API {method} {path} returned {resp.status_code}: {err}")
    return resp.status_code, payload


def send_tx(w3: Web3, sender: str, fn: Any, *, timeout: int = 30) -> dict[str, Any]:
    """Send an unlocked Anvil transaction and wait for its mined receipt."""
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            tx_hash = fn.transact({"from": sender})
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=timeout)
            if receipt["status"] != 1:
                raise RuntimeError(f"Transaction reverted: {tx_hash.hex()}")
            return receipt
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if "nonce" in str(exc).lower() and attempt < 2:
                time.sleep(0.5)
                continue
            raise
    raise RuntimeError(f"Transaction failed after retries: {last_err}")


def share_atoms(value: str | int | float) -> int:
    dec = Decimal(str(value))
    scaled = dec * Decimal(1_000_000)
    if scaled != int(scaled) or scaled < 0:
        raise ValueError(f"Share quantity must be non-negative with <= 6 decimals: {value}")
    return int(scaled)


def collateral_atoms(price_atoms: int, shares: int) -> int:
    return (price_atoms * shares + 999_999) // 1_000_000


def build_chain_order(
    maker: str,
    market: dict[str, Any],
    token_id: str,
    is_buy: bool,
    price_atoms: int,
    quantity: str | int,
    expiry: int,
    salt: int,
) -> dict[str, Any]:
    shares = share_atoms(quantity)
    notional = collateral_atoms(price_atoms, shares)
    return {
        "maker": Web3.to_checksum_address(maker),
        "marketId": market["marketHash"],
        "tokenId": str(token_id),
        "isBuy": bool(is_buy),
        "makerAmount": str(notional if is_buy else shares),
        "takerAmount": str(shares if is_buy else notional),
        "salt": str(salt),
        "expiry": str(expiry),
    }


def order_to_struct_tuple(order: dict[str, Any]) -> tuple[Any, ...]:
    market_hash_hex = order["marketId"]
    market_bytes = bytes.fromhex(
        market_hash_hex[2:] if market_hash_hex.startswith("0x") else market_hash_hex
    )
    return (
        Web3.to_checksum_address(order["maker"]),
        market_bytes,
        int(order["tokenId"]),
        bool(order["isBuy"]),
        int(order["makerAmount"]),
        int(order["takerAmount"]),
        int(order["salt"]),
        int(order["expiry"]),
    )


def sign_eip712_order(
    w3: Web3, account: str, order: dict[str, Any], exchange_address: str
) -> str:
    typed_data = {
        "domain": {
            "name": "MindBet Binary CLOB",
            "version": "1",
            "chainId": EXPECTED_CHAIN_ID,
            "verifyingContract": Web3.to_checksum_address(exchange_address),
        },
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "Order": [
                {"name": "maker", "type": "address"},
                {"name": "marketId", "type": "bytes32"},
                {"name": "tokenId", "type": "uint256"},
                {"name": "isBuy", "type": "bool"},
                {"name": "makerAmount", "type": "uint256"},
                {"name": "takerAmount", "type": "uint256"},
                {"name": "salt", "type": "uint256"},
                {"name": "expiry", "type": "uint256"},
            ],
        },
        "primaryType": "Order",
        "message": order,
    }
    resp = w3.provider.make_request(
        "eth_signTypedData_v4",
        [Web3.to_checksum_address(account), json.dumps(typed_data)],
    )
    if "error" in resp:
        raise RuntimeError(f"eth_signTypedData_v4 failed: {resp['error']}")
    sig = resp["result"]
    if not isinstance(sig, str) or len(bytes.fromhex(sig.removeprefix("0x"))) != 65:
        raise RuntimeError(f"Unexpected EIP-712 signature length: {sig}")
    return sig


def wait_open_btc_5m_market(timeout_seconds: int = 60) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    last_seen: list[str] = []
    while time.monotonic() < deadline:
        _, payload = api_request("GET", "/api/v1/markets")
        markets = payload.get("markets", [])
        last_seen = [
            f"{m.get('id')}:{m.get('status')}:{m.get('remainingSeconds')}s"
            for m in markets
            if m.get("asset") == "BTC" and m.get("duration") == "5m"
        ]
        for market in markets:
            if (
                market.get("asset") == "BTC"
                and market.get("duration") == "5m"
                and market.get("status") == "OPEN"
                and market.get("oracleType") == "chainlink-feed"
                and int(market.get("remainingSeconds") or 0) > 30
                and str(market.get("openingPriceE18") or "").isdigit()
                and int(market.get("openingPriceE18") or "0") > 0
                and bool(market.get("openingObservedAt"))
                and str(market.get("openingRoundId") or "0") != "0"
            ):
                return market
        time.sleep(1.0)
    raise RuntimeError(
        f"No open BTC 5m chainlink-feed market appeared within {timeout_seconds}s "
        f"(last seen: {last_seen})"
    )


def find_empty_open_market(preferred_id: str | None = None) -> dict[str, Any]:
    _, payload = api_request("GET", "/api/v1/markets")
    candidates = [
        m
        for m in payload.get("markets", [])
        if m.get("status") == "OPEN" and int(m.get("remainingSeconds") or 0) > 60
    ]
    if preferred_id is not None:
        candidates.sort(key=lambda m: (0 if m.get("id") == preferred_id else 1))
    for market in candidates:
        _, ob = api_request(
            "GET", f"/api/v1/markets/{quote(market['id'], safe='')}/orderbook?outcome=UP"
        )
        snap = ob.get("snapshot", {})
        if not snap.get("asks") and not snap.get("bids"):
            return market
    raise RuntimeError("No open market with an empty UP orderbook is available for maker-price test")


def cancel_resting_orders(
    w3: Web3, exchange: Any, placed_orders: list[dict[str, Any]]
) -> int:
    cancelled_count = 0
    for item in placed_orders:
        order = item["order"]
        maker = order["maker"]
        order_id = item["id"]
        try:
            _, resp = api_request("GET", f"/api/v1/orders?wallet={quote(maker, safe='')}")
            orders = resp.get("orders", [])
        except Exception:  # noqa: BLE001
            continue
        is_open = any(
            o.get("id") == order_id
            and o.get("status") in ("OPEN", "PARTIALLY_FILLED")
            for o in orders
        )
        if not is_open:
            continue
        send_tx(
            w3,
            maker,
            exchange.functions.cancelOrder(order_to_struct_tuple(order)),
        )
        api_request(
            "DELETE",
            f"/api/v1/orders/{quote(order_id, safe='')}?wallet={quote(maker, safe='')}",
            allow_status=(200, 204, 404),
        )
        cancelled_count += 1
    return cancelled_count


def main() -> int:
    assert_local_url("ANVIL_RPC_URL", ANVIL_RPC_URL)
    assert_local_url("API_URL", API_URL)
    assert_local_url("FRONTEND_URL", FRONTEND_URL)

    # ------------------------------------------------------------------
    # 1. Verify Anvil chain ID == 31337
    # ------------------------------------------------------------------
    w3 = Web3(Web3.HTTPProvider(ANVIL_RPC_URL, request_kwargs={"timeout": 30}))
    if not w3.is_connected():
        raise RuntimeError(f"Cannot connect to Anvil RPC at {ANVIL_RPC_URL}")
    chain_id = w3.eth.chain_id
    if chain_id != EXPECTED_CHAIN_ID:
        raise RuntimeError(f"Expected chainId {EXPECTED_CHAIN_ID}, got {chain_id}")
    print(f"PASS [1/7] Anvil RPC live at {ANVIL_RPC_URL} (eth_chainId={chain_id})")

    # ------------------------------------------------------------------
    # 2. Verify Go API /healthz
    # ------------------------------------------------------------------
    _, health = api_request("GET", "/healthz")
    if (
        health.get("mode") != "anvil-base-fork"
        or health.get("contractsLive") is not True
        or int(health.get("markets") or 0) < 8
    ):
        raise RuntimeError(f"Unexpected /healthz payload: {health}")
    print(
        f"PASS [2/7] Go API /healthz ready (mode={health['mode']}, "
        f"contractsLive={health['contractsLive']}, markets={health['markets']})"
    )

    # ------------------------------------------------------------------
    # 3. Verify Go API /api/v1/config & live Vyper contract bytecode
    # ------------------------------------------------------------------
    _, config = api_request("GET", "/api/v1/config")
    settlement_oracle = config.get("settlementOracle") or {}
    if settlement_oracle.get("mode") != "chainlink-feed":
        raise RuntimeError(
            f"Expected settlementOracle.mode == 'chainlink-feed', got {settlement_oracle}"
        )
    if (
        "exchangeSettlementVersion" in config
        and int(config["exchangeSettlementVersion"]) != 3
    ):
        raise RuntimeError(
            f"Expected exchangeSettlementVersion == 3, got {config['exchangeSettlementVersion']}"
        )

    contracts_cfg: dict[str, str] = config.get("contracts") or {}
    if not contracts_cfg:
        raise RuntimeError("Missing contracts map in /api/v1/config")
    for key, addr in contracts_cfg.items():
        if not addr or addr == "0x0000000000000000000000000000000000000000":
            raise RuntimeError(f"Contract address missing/zero for {key}: {addr}")
        checksum = Web3.to_checksum_address(addr)
        code = w3.eth.get_code(checksum)
        if not code:
            raise RuntimeError(f"No bytecode deployed for {key} at {checksum}")

    exchange_addr = Web3.to_checksum_address(contracts_cfg["exchange"])
    collateral_addr = Web3.to_checksum_address(contracts_cfg["collateral"])
    ctf_addr = Web3.to_checksum_address(contracts_cfg["conditionalTokens"])

    exchange = w3.eth.contract(address=exchange_addr, abi=load_abi("BinaryCLOBExchange"))
    usdc = w3.eth.contract(address=collateral_addr, abi=load_abi("MockERC20"))
    ctf = w3.eth.contract(address=ctf_addr, abi=load_abi("ConditionalTokens"))

    settlement_version = exchange.functions.settlementVersion().call()
    if settlement_version != 3:
        raise RuntimeError(
            f"Expected exchange.settlementVersion() == 3, got {settlement_version}"
        )
    print(
        f"PASS [3/7] /api/v1/config chainlink-feed, exchange settlementVersion={settlement_version}, "
        f"all {len(contracts_cfg)} Vyper contracts have live bytecode"
    )

    # ------------------------------------------------------------------
    # 4. Verify all 5 LocalTwapAggregatorV3 feeds
    # ------------------------------------------------------------------
    feed_abi = load_abi("LocalTwapAggregatorV3")
    feed_summaries: list[str] = []
    for feed_key in LOCAL_TWAP_FEED_KEYS:
        addr = contracts_cfg.get(feed_key)
        if not addr:
            raise RuntimeError(f"Missing {feed_key} in /api/v1/config contracts")
        feed = w3.eth.contract(address=Web3.to_checksum_address(addr), abi=feed_abi)
        latest_round_id = feed.functions.latestRoundId().call()
        if latest_round_id <= 0:
            raise RuntimeError(f"{feed_key} has latestRoundId={latest_round_id}")
        rid, answer, _started_at, updated_at, _answered_in_round = (
            feed.functions.latestRoundData().call()
        )
        if rid != latest_round_id or answer <= 0 or updated_at <= 0:
            raise RuntimeError(
                f"{feed_key} returned invalid latestRoundData: "
                f"(roundId={rid}, answer={answer}, updatedAt={updated_at})"
            )
        feed_summaries.append(f"{feed_key.replace('LocalTwapFeed', '').upper()}=r{rid}")
    print(f"PASS [4/7] All 5 LocalTwapAggregatorV3 feeds live ({', '.join(feed_summaries)})")

    # ------------------------------------------------------------------
    # 5. Wait up to 60s for an OPEN BTC 5m Chainlink market
    # ------------------------------------------------------------------
    market = wait_open_btc_5m_market(timeout_seconds=60)
    print(
        f"PASS [5/7] Open BTC 5m market ready: id={market['id']} "
        f"oracleType={market['oracleType']} openingPriceE18={market['openingPriceE18']} "
        f"openingRoundId={market['openingRoundId']} openingObservedAt={market['openingObservedAt']}"
    )

    # ------------------------------------------------------------------
    # 6. Full on-chain + Go CLOB trading cycle (IOC guard + 0.125 fill + maker-price multi-level)
    # ------------------------------------------------------------------
    anvil_accounts = [Web3.to_checksum_address(a) for a in w3.eth.accounts]
    if len(anvil_accounts) < 3:
        raise RuntimeError(f"Expected at least 3 unlocked Anvil accounts, got {len(anvil_accounts)}")

    fee_collector = Web3.to_checksum_address(exchange.functions.feeCollector().call())
    # Choose buyer & seller from Anvil accounts while avoiding aliasing feeCollector
    # (in default Vyper deployment account 0 is both deployer/feeCollector and API relayer).
    trading_accounts = [
        a for a in anvil_accounts if a.lower() != fee_collector.lower()
    ]
    buyer = trading_accounts[0]
    seller = trading_accounts[1]

    placed_orders: list[dict[str, Any]] = []
    salt_base = int(time.time() * 1000) * 1000
    salt_counter = 0

    def next_salt() -> int:
        nonlocal salt_counter
        salt_counter += 1
        return salt_base + salt_counter

    def post_order(
        target_market: dict[str, Any],
        wallet: str,
        side: str,
        price_atoms: int,
        quantity: str | int,
        *,
        order_type: str = "LIMIT",
        tif: str = "GTC",
        expiry: int,
        order_id: str,
        allow_status: tuple[int, ...] = (200, 201),
    ) -> tuple[int, Any, dict[str, Any]]:
        is_buy = side == "BUY"
        chain_order = build_chain_order(
            wallet,
            target_market,
            target_market["upTokenId"],
            is_buy,
            price_atoms,
            quantity,
            expiry,
            next_salt(),
        )
        signature = sign_eip712_order(w3, wallet, chain_order, exchange_addr)
        status, body = api_request(
            "POST",
            f"/api/v1/markets/{quote(target_market['id'], safe='')}/orders",
            json_body={
                "id": order_id,
                "wallet": wallet,
                "outcome": "UP",
                "side": side,
                "type": order_type,
                "tif": tif,
                "price": price_atoms,
                "quantity": share_atoms(quantity),
                "chainOrder": chain_order,
                "signature": signature,
            },
            allow_status=allow_status,
        )
        if status in (200, 201):
            placed_orders.append({"id": order_id, "order": chain_order})
        return status, body, chain_order

    try:
        # ---- Step 6a: Setup, protected MARKET IOC rejection, and 0.125 share match ----
        token_id = int(market["upTokenId"])
        condition_id = bytes.fromhex(market["conditionId"].removeprefix("0x"))
        split_amount = 10_000_000  # 10 shares

        send_tx(w3, seller, usdc.functions.mint(seller, split_amount))
        send_tx(w3, buyer, usdc.functions.mint(buyer, 20_000_000))
        send_tx(w3, seller, usdc.functions.approve(ctf_addr, MAX_UINT256))
        if ctf.functions.getOutcomeSlotCount(condition_id).call() != 2:
            raise RuntimeError("CTF condition not prepared with 2 outcome slots")
        send_tx(
            w3,
            seller,
            ctf.functions.splitPosition(
                collateral_addr, ZERO_BYTES32, condition_id, [1, 2], split_amount
            ),
        )
        send_tx(w3, seller, ctf.functions.setApprovalForAll(exchange_addr, True))
        send_tx(w3, buyer, usdc.functions.approve(exchange_addr, MAX_UINT256))

        latest_ts = int(w3.eth.get_block("latest")["timestamp"])
        expiry = latest_ts + 3600
        run_tag = str(int(time.time() * 1000))

        # Place high resting SELL ask at 70c (1 share)
        _, high_ask_resp, _ = post_order(
            market,
            seller,
            "SELL",
            700_000,
            1,
            expiry=expiry,
            order_id=f"vyper-e2e-high-ask-{run_tag}",
        )
        if high_ask_resp.get("settlement") != "RESTING_OFFCHAIN" or high_ask_resp.get("fills"):
            raise RuntimeError(f"Expected high ask RESTING_OFFCHAIN, got: {high_ask_resp}")

        # Protected MARKET IOC BUY capped at 60c -> expect 409 ("no available liquidity")
        guard_status, guard_body, _ = post_order(
            market,
            buyer,
            "BUY",
            600_000,
            1,
            order_type="MARKET",
            tif="IOC",
            expiry=expiry,
            order_id=f"vyper-e2e-guard-{run_tag}",
            allow_status=(409,),
        )
        if guard_status != 409 or "no available liquidity" not in str(guard_body.get("error", "")):
            raise RuntimeError(
                f"Expected 409 no available liquidity, got status={guard_status} body={guard_body}"
            )

        # Place resting SELL at 50c for 0.125 shares (125_000 raw units)
        _, sell_resp, _ = post_order(
            market,
            seller,
            "SELL",
            500_000,
            "0.125",
            expiry=expiry,
            order_id=f"vyper-e2e-sell-{run_tag}",
        )
        if sell_resp.get("settlement") != "RESTING_OFFCHAIN" or sell_resp.get("fills"):
            raise RuntimeError(f"Expected 50c sell RESTING_OFFCHAIN, got: {sell_resp}")

        buyer_pos_before = ctf.functions.balanceOf(buyer, token_id).call()
        seller_pos_before = ctf.functions.balanceOf(seller, token_id).call()
        fee_pos_before = ctf.functions.balanceOf(fee_collector, token_id).call()

        # Cross with MARKET IOC BUY at 60c for 0.125 shares
        _, buy_resp, _ = post_order(
            market,
            buyer,
            "BUY",
            600_000,
            "0.125",
            order_type="MARKET",
            tif="IOC",
            expiry=expiry,
            order_id=f"vyper-e2e-market-buy-{run_tag}",
        )
        tx_hashes = buy_resp.get("transactionHashes") or []
        if buy_resp.get("settlement") != "CONFIRMED_ONCHAIN" or not tx_hashes:
            raise RuntimeError(f"Expected CONFIRMED_ONCHAIN for market IOC buy, got: {buy_resp}")
        buy_order_rec = buy_resp.get("order") or {}
        if (
            buy_order_rec.get("type") != "MARKET"
            or int(buy_order_rec.get("price") or 0) != 600_000
            or int(buy_order_rec.get("filled") or 0) != 125_000
        ):
            raise RuntimeError(f"Market IOC order history mismatch: {buy_order_rec}")

        receipt = w3.eth.get_transaction_receipt(tx_hashes[0])
        if receipt["status"] != 1:
            raise RuntimeError(f"Exchange match tx failed: {tx_hashes[0]}")

        # Verify resting 70c ask was preserved
        _, ob_after = api_request(
            "GET", f"/api/v1/markets/{quote(market['id'], safe='')}/orderbook?outcome=UP"
        )
        if not any(
            o.get("id") == high_ask_resp["order"]["id"]
            for o in (ob_after.get("snapshot", {}).get("asks") or [])
        ):
            raise RuntimeError("Resting 70c ask was unexpectedly removed")

        # Verify exact CTF position deltas (+122_500 buyer, -125_000 seller, +2_500 feeCollector)
        buyer_pos_after = ctf.functions.balanceOf(buyer, token_id).call()
        seller_pos_after = ctf.functions.balanceOf(seller, token_id).call()
        fee_pos_after = ctf.functions.balanceOf(fee_collector, token_id).call()
        if buyer_pos_after - buyer_pos_before != 122_500:
            raise RuntimeError(
                f"Buyer CTF delta mismatch: expected +122500, got {buyer_pos_after - buyer_pos_before}"
            )
        if seller_pos_before - seller_pos_after != 125_000:
            raise RuntimeError(
                f"Seller CTF delta mismatch: expected -125000, got {seller_pos_before - seller_pos_after}"
            )
        if fee_pos_after - fee_pos_before != 2_500:
            raise RuntimeError(
                f"feeCollector CTF delta mismatch: expected +2500, got {fee_pos_after - fee_pos_before}"
            )

        # Verify live /api/v1/portfolio and /api/v1/orders
        _, portfolio = api_request(
            "GET", f"/api/v1/portfolio?wallet={quote(buyer, safe='')}"
        )
        if portfolio.get("simulation") is not False or int(
            (portfolio.get("portfolio") or {}).get("collateral") or 0
        ) <= 0:
            raise RuntimeError(f"Live portfolio collateral mismatch: {portfolio}")
        pos_entry = next(
            (
                p
                for p in (portfolio.get("positions") or [])
                if p.get("marketId") == market["id"] and p.get("outcome") == "UP"
            ),
            None,
        )
        if (
            not pos_entry
            or int(pos_entry.get("quantity") or 0) != buyer_pos_after
            or pos_entry.get("conditionId") != market["conditionId"]
            or pos_entry.get("costBasisKnown") is not True
            or pos_entry.get("pnlKnown") is not True
        ):
            raise RuntimeError(f"Live portfolio position mismatch: {pos_entry}")
        if buyer_pos_before == 0 and (
            int(pos_entry.get("averageBuyPrice") or 0) != 510_204
            or int(pos_entry.get("costBasis") or 0) != 62_500
        ):
            raise RuntimeError(
                f"Live portfolio cost basis mismatch on fresh position: {pos_entry}"
            )

        _, orders_payload = api_request(
            "GET", f"/api/v1/orders?wallet={quote(buyer, safe='')}"
        )
        if not any(
            o.get("id") == buy_order_rec["id"]
            and o.get("type") == "MARKET"
            and int(o.get("filled") or 0) == 125_000
            for o in (orders_payload.get("orders") or [])
        ):
            raise RuntimeError("Live /api/v1/orders missing confirmed MARKET IOC fill")

        # Cancel resting 70c ask before Step 6b so orderbook is clean
        cancel_resting_orders(w3, exchange, placed_orders)

        print(
            f"PASS [6a/7] Protected IOC guard (409), 0.125 fill confirmed tx={tx_hashes[0]} "
            f"(buyer=+122500, seller=-125000, feeCollector=+2500 shares; portfolio & orders verified)"
        )

        # ---- Step 6b: Maker-price multi-level fill (2 @ 48c, 3 @ 45c vs MARKET SELL 5 @ 45c) ----
        mp_market = find_empty_open_market(preferred_id=market["id"])
        mp_condition_id = bytes.fromhex(mp_market["conditionId"].removeprefix("0x"))
        mp_shares = 5_000_000  # 5 shares

        send_tx(w3, buyer, usdc.functions.mint(buyer, 10_000_000))
        send_tx(w3, seller, usdc.functions.mint(seller, mp_shares))
        send_tx(w3, buyer, usdc.functions.approve(exchange_addr, MAX_UINT256))
        send_tx(w3, seller, usdc.functions.approve(ctf_addr, MAX_UINT256))
        send_tx(
            w3,
            seller,
            ctf.functions.splitPosition(
                collateral_addr, ZERO_BYTES32, mp_condition_id, [1, 2], mp_shares
            ),
        )
        send_tx(w3, seller, ctf.functions.setApprovalForAll(exchange_addr, True))

        buyer_usdc_before = usdc.functions.balanceOf(buyer).call()
        seller_usdc_before = usdc.functions.balanceOf(seller).call()
        fee_usdc_before = usdc.functions.balanceOf(fee_collector).call()
        mp_expiry = int(w3.eth.get_block("latest")["timestamp"]) + 7200

        _, bid1_resp, _ = post_order(
            mp_market,
            buyer,
            "BUY",
            480_000,
            2,
            expiry=mp_expiry,
            order_id=f"vyper-e2e-mp-bid1-{run_tag}",
        )
        if bid1_resp.get("settlement") != "RESTING_OFFCHAIN":
            raise RuntimeError(f"Expected 48c bid RESTING_OFFCHAIN, got: {bid1_resp}")

        _, bid2_resp, _ = post_order(
            mp_market,
            buyer,
            "BUY",
            450_000,
            3,
            expiry=mp_expiry,
            order_id=f"vyper-e2e-mp-bid2-{run_tag}",
        )
        if bid2_resp.get("settlement") != "RESTING_OFFCHAIN":
            raise RuntimeError(f"Expected 45c bid RESTING_OFFCHAIN, got: {bid2_resp}")

        _, sell_mp_resp, _ = post_order(
            mp_market,
            seller,
            "SELL",
            450_000,
            5,
            order_type="MARKET",
            tif="IOC",
            expiry=mp_expiry,
            order_id=f"vyper-e2e-mp-sell-{run_tag}",
        )
        fills = sell_mp_resp.get("fills") or []
        mp_tx_hashes = sell_mp_resp.get("transactionHashes") or []
        if (
            sell_mp_resp.get("settlement") != "CONFIRMED_ONCHAIN"
            or len(fills) != 2
            or int(fills[0].get("price") or 0) != 480_000
            or int(fills[1].get("price") or 0) != 450_000
        ):
            raise RuntimeError(
                f"Expected 2 confirmed maker-price fills at 48c & 45c, got: {sell_mp_resp}"
            )

        buyer_usdc_after = usdc.functions.balanceOf(buyer).call()
        seller_usdc_after = usdc.functions.balanceOf(seller).call()
        fee_usdc_after = usdc.functions.balanceOf(fee_collector).call()

        if seller_usdc_after - seller_usdc_before != 2_263_800:
            raise RuntimeError(
                f"Seller USDC delta mismatch: expected +2263800, got {seller_usdc_after - seller_usdc_before}"
            )
        if buyer_usdc_before - buyer_usdc_after != 2_310_000:
            raise RuntimeError(
                f"Buyer USDC debit mismatch: expected 2310000, got {buyer_usdc_before - buyer_usdc_after}"
            )
        if fee_usdc_after - fee_usdc_before != 46_200:
            raise RuntimeError(
                f"feeCollector USDC delta mismatch: expected +46200, got {fee_usdc_after - fee_usdc_before}"
            )

        event_collateral = 0
        for tx_hash in mp_tx_hashes:
            mp_receipt = w3.eth.get_transaction_receipt(tx_hash)
            if mp_receipt["status"] != 1:
                raise RuntimeError(f"Maker-price tx reverted: {tx_hash}")
            for log in mp_receipt["logs"]:
                topics = log.get("topics") or []
                if (
                    log["address"].lower() == exchange_addr.lower()
                    and len(topics) == 4
                    and ("0x" + topics[0].hex().removeprefix("0x")).lower()
                    == ORDERS_MATCHED_TOPIC
                ):
                    data_bytes = (
                        bytes(log["data"])
                        if isinstance(log["data"], (bytes, bytearray))
                        else bytes.fromhex(str(log["data"]).removeprefix("0x"))
                    )
                    # Non-indexed layout: word0=tokenId, word1=tokenAmount, word2=collateralAmount
                    event_collateral += int.from_bytes(data_bytes[64:96], "big")

        if event_collateral != 2_310_000:
            raise RuntimeError(
                f"OrdersMatched event collateral mismatch: expected 2310000, got {event_collateral}"
            )

        print(
            f"PASS [6b/7] Maker-price multi-level fill on {mp_market['id']}: "
            f"2 fills (48c, 45c), seller=+2263800 USDC, buyer=-2310000 USDC, "
            f"feeCollector=+46200 USDC, OrdersMatched collateral={event_collateral}"
        )
    finally:
        cleaned = cancel_resting_orders(w3, exchange, placed_orders)
        if cleaned:
            print(f"INFO Cleaned up {cleaned} resting order(s) on-chain and in API")

    # ------------------------------------------------------------------
    # 7. Verify Frontend HTTP server injects Vyper API & Anvil ports
    # ------------------------------------------------------------------
    fe_resp = requests.get(f"{FRONTEND_URL}/", timeout=15)
    if fe_resp.status_code != 200:
        raise RuntimeError(
            f"Frontend {FRONTEND_URL}/ returned HTTP {fe_resp.status_code}"
        )
    fe_html = fe_resp.text
    api_port = urlparse(API_URL).port
    anvil_port = urlparse(ANVIL_RPC_URL).port

    api_match = re.search(
        r"MIND_BET_API_BASE\s*=\s*(?:(['\"])([^'\"]+)\1|(window\.location\.origin))",
        fe_html,
    )
    rpc_match = re.search(
        r"MIND_BET_ANVIL_RPC\s*=\s*(?:(['\"])([^'\"]+)\1|(window\.location\.origin\s*\+\s*['\"]/rpc['\"]))",
        fe_html,
    )
    if not api_match or not rpc_match:
        raise RuntimeError(
            "Frontend HTML missing injected MIND_BET_API_BASE or MIND_BET_ANVIL_RPC"
        )
    injected_api = api_match.group(2) or api_match.group(3)
    injected_rpc = rpc_match.group(2) or rpc_match.group(3)
    if injected_api == "window.location.origin":
        proxied = requests.get(f"{FRONTEND_URL}/api/v1/config", timeout=15)
        if proxied.status_code != 200 or proxied.json().get("settlementOracle", {}).get("mode") != "chainlink-feed":
            raise RuntimeError("Frontend same-origin /api/v1/config proxy check failed")
    elif api_port and f":{api_port}" not in injected_api:
        raise RuntimeError(
            f"Frontend MIND_BET_API_BASE={injected_api!r} does not target Vyper API port {api_port}"
        )
    if "/rpc" in injected_rpc and "window.location.origin" in injected_rpc:
        rpc_proxied = requests.post(
            f"{FRONTEND_URL}/rpc",
            json={"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []},
            timeout=15,
        )
        if rpc_proxied.status_code != 200 or int(rpc_proxied.json().get("result", "0x0"), 16) != EXPECTED_CHAIN_ID:
            raise RuntimeError("Frontend same-origin /rpc proxy check failed")
    elif anvil_port and f":{anvil_port}" not in injected_rpc:
        raise RuntimeError(
            f"Frontend MIND_BET_ANVIL_RPC={injected_rpc!r} does not target Vyper Anvil port {anvil_port}"
        )
    print(
        f"PASS [7/7] Frontend live at {FRONTEND_URL}/ "
        f"(MIND_BET_API_BASE={injected_api}, MIND_BET_ANVIL_RPC={injected_rpc})"
    )

    print(
        f"PASS ALL VYPER E2E CHECKS (buyer={buyer}, seller={seller}, "
        f"feeCollector={fee_collector}, exchange={exchange_addr})"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL {exc}", file=sys.stderr)
        raise SystemExit(1)
