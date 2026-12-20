#!/usr/bin/env python3
"""Seed realistic on-chain liquidity, resting CLOB orderbooks, and live trades
for all currently OPEN markets on the local Vyper Anvil stack.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from web3 import Web3


VYPER_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = VYPER_DIR / "contracts" / "build"

ANVIL_RPC_URL = os.environ.get("ANVIL_RPC_URL", "http://127.0.0.1:28545").rstrip("/")
API_URL = os.environ.get("API_URL", "http://127.0.0.1:18188").rstrip("/")
ZERO_BYTES32 = b"\x00" * 32
MAX_UINT256 = (1 << 256) - 1


def load_abi(name: str) -> list[dict[str, Any]]:
    return json.loads((BUILD_DIR / f"{name}.json").read_text(encoding="utf-8"))["abi"]


def collateral_atoms(price_atoms: int, shares_atoms: int) -> int:
    return (price_atoms * shares_atoms + 999_999) // 1_000_000


def sign_eip712_order(
    w3: Web3, account: str, exchange: str, order: dict[str, Any]
) -> str:
    typed_data = {
        "domain": {
            "name": "MindBet Binary CLOB",
            "version": "1",
            "chainId": 31337,
            "verifyingContract": exchange,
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
        "eth_signTypedData_v4", [account, json.dumps(typed_data)]
    )
    if "error" in resp:
        raise RuntimeError(f"eth_signTypedData_v4 failed: {resp['error']}")
    return resp["result"]


def post_order(
    market: dict[str, Any],
    w3: Web3,
    exchange: str,
    wallet: str,
    outcome: str,
    side: str,
    price_atoms: int,
    shares_whole: int,
    expiry: int,
    salt: int,
    order_type: str = "LIMIT",
    tif: str = "GTC",
) -> dict[str, Any]:
    shares = shares_whole * 1_000_000
    notional = collateral_atoms(price_atoms, shares)
    is_buy = side == "BUY"
    token_id = str(market["upTokenId"] if outcome == "UP" else market["downTokenId"])
    chain_order = {
        "maker": wallet,
        "marketId": market["marketHash"],
        "tokenId": token_id,
        "isBuy": is_buy,
        "makerAmount": str(notional if is_buy else shares),
        "takerAmount": str(shares if is_buy else notional),
        "salt": str(salt),
        "expiry": str(expiry),
    }
    sig = sign_eip712_order(w3, wallet, exchange, chain_order)
    order_id = f"seed-{market['asset'].lower()}-{market['duration']}-{outcome.lower()}-{side.lower()}-{salt}"
    resp = requests.post(
        f"{API_URL}/api/v1/markets/{quote(market['id'], safe='')}/orders",
        json={
            "id": order_id,
            "wallet": wallet,
            "outcome": outcome,
            "side": side,
            "type": order_type,
            "tif": tif,
            "price": price_atoms,
            "quantity": shares,
            "chainOrder": chain_order,
            "signature": sig,
        },
        timeout=30,
    )
    data = resp.json()
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Order {order_id} rejected ({resp.status_code}): {data}")
    return data


def main() -> int:
    w3 = Web3(Web3.HTTPProvider(ANVIL_RPC_URL, request_kwargs={"timeout": 30}))
    if not w3.is_connected() or w3.eth.chain_id != 31337:
        raise RuntimeError(f"Expected local Anvil 31337 at {ANVIL_RPC_URL}")

    cfg = requests.get(f"{API_URL}/api/v1/config", timeout=15).json()
    contracts = cfg["contracts"]
    usdc = w3.eth.contract(
        address=Web3.to_checksum_address(contracts["collateral"]),
        abi=load_abi("MockERC20"),
    )
    ctf = w3.eth.contract(
        address=Web3.to_checksum_address(contracts["conditionalTokens"]),
        abi=load_abi("ConditionalTokens"),
    )
    exchange_addr = Web3.to_checksum_address(contracts["exchange"])

    accounts = [Web3.to_checksum_address(a) for a in w3.eth.accounts]
    # Account 0 = demo wallet / buyer-1; Account 1 = maker-buyer; Account 2 = maker-seller; Account 3 = taker
    buyer_maker = accounts[1]
    seller_maker = accounts[2]
    taker_acct = accounts[3]

    # Fund & approve accounts in one batch
    tx_hashes = []
    for acct in (accounts[0], buyer_maker, seller_maker, taker_acct):
        if usdc.functions.balanceOf(acct).call() < 5_000_000 * 10**6:
            tx_hashes.append(usdc.functions.mint(acct, 10_000_000 * 10**6).transact({"from": acct}))
        if usdc.functions.allowance(acct, exchange_addr).call() < 10**18:
            tx_hashes.append(usdc.functions.approve(exchange_addr, MAX_UINT256).transact({"from": acct}))
        if usdc.functions.allowance(acct, ctf.address).call() < 10**18:
            tx_hashes.append(usdc.functions.approve(ctf.address, MAX_UINT256).transact({"from": acct}))
        if not ctf.functions.isApprovedForAll(acct, exchange_addr).call():
            tx_hashes.append(ctf.functions.setApprovalForAll(exchange_addr, True).transact({"from": acct}))
    for h in tx_hashes:
        r = w3.eth.wait_for_transaction_receipt(h, timeout=30)
        assert r["status"] == 1

    markets = requests.get(f"{API_URL}/api/v1/markets", timeout=15).json()["markets"]
    open_markets = [
        m for m in markets if m.get("status") == "OPEN" and int(m.get("remainingSeconds", 0)) > 45
    ]
    print(f"Found {len(open_markets)} OPEN markets to seed with live CLOB depth & trades.")

    # Split CTF complete sets for seller_maker across all OPEN markets in parallel
    split_hashes = []
    for m in open_markets:
        cond_id = bytes.fromhex(m["conditionId"].removeprefix("0x"))
        up_id = int(m["upTokenId"])
        if ctf.functions.balanceOf(seller_maker, up_id).call() < 400 * 1_000_000:
            split_hashes.append(
                ctf.functions.splitPosition(
                    usdc.address, ZERO_BYTES32, cond_id, [1, 2], 500 * 1_000_000
                ).transact({"from": seller_maker})
            )
    for h in split_hashes:
        r = w3.eth.wait_for_transaction_receipt(h, timeout=30)
        assert r["status"] == 1

    latest_ts = int(w3.eth.get_block("latest")["timestamp"])
    expiry = latest_ts + 86400
    salt = int(time.time() * 1000) * 100

    for idx, m in enumerate(open_markets):
        # Skip if already seeded with bids & asks
        ob = requests.get(
            f"{API_URL}/api/v1/markets/{quote(m['id'], safe='')}/orderbook?outcome=UP",
            timeout=15,
        ).json()
        if ob["snapshot"]["bids"] and ob["snapshot"]["asks"]:
            print(f"  [skip] {m['id']} already has orderbook depth")
            continue

        # Compute realistic mid-price skewed slightly by live price vs target
        target = int(m.get("targetPrice") or 0)
        current = int(m.get("currentAssetPrice") or 0)
        if target > 0 and current > 0:
            diff_bps = ((current - target) * 10_000) // target
            mid_cents = max(35, min(65, 50 + max(-12, min(12, diff_bps // 2))))
        else:
            mid_cents = 50 + ((idx % 5) - 2) * 3

        up_bids = [
            ((mid_cents - 2) * 10_000, 20),
            ((mid_cents - 4) * 10_000, 35),
            ((mid_cents - 7) * 10_000, 50),
            ((mid_cents - 10) * 10_000, 75),
        ]
        up_asks = [
            ((mid_cents + 2) * 10_000, 20),
            ((mid_cents + 4) * 10_000, 35),
            ((mid_cents + 7) * 10_000, 50),
            ((mid_cents + 10) * 10_000, 75),
        ]
        down_mid = 100 - mid_cents
        down_bids = [
            ((down_mid - 2) * 10_000, 20),
            ((down_mid - 5) * 10_000, 40),
            ((down_mid - 8) * 10_000, 60),
        ]
        down_asks = [
            ((down_mid + 2) * 10_000, 20),
            ((down_mid + 5) * 10_000, 40),
            ((down_mid + 8) * 10_000, 60),
        ]

        try:
            for price, qty in up_bids:
                salt += 1
                post_order(m, w3, exchange_addr, buyer_maker, "UP", "BUY", price, qty, expiry, salt)
            for price, qty in up_asks:
                salt += 1
                post_order(m, w3, exchange_addr, seller_maker, "UP", "SELL", price, qty, expiry, salt)
            for price, qty in down_bids:
                salt += 1
                post_order(m, w3, exchange_addr, buyer_maker, "DOWN", "BUY", price, qty, expiry, salt)
            for price, qty in down_asks:
                salt += 1
                post_order(m, w3, exchange_addr, seller_maker, "DOWN", "SELL", price, qty, expiry, salt)

            # Execute 1 real on-chain trade (buy 5 UP shares at best ask) so Volume & Last Trade populate!
            best_ask_price = up_asks[0][0]
            salt += 1
            trade = post_order(
                m,
                w3,
                exchange_addr,
                taker_acct,
                "UP",
                "BUY",
                best_ask_price,
                5,
                expiry,
                salt,
                order_type="MARKET",
                tif="IOC",
            )
            tx = (trade.get("transactionHashes") or [""])[0]
            print(
                f"  [seeded] {m['id']:<28} mid={mid_cents}c  bids=4/3  asks=4/3  trade_tx={tx[:14]}..."
            )
        except Exception as exc:  # noqa: BLE001
            print(f"  [warn] skipped {m['id']}: {exc}")

    print("Done seeding live Vyper Anvil CLOB orderbooks and trades!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
