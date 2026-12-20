"""Unit tests for BinaryCLOBExchange.vy (ported from Exchange.t.sol + security checks)."""

from __future__ import annotations

from typing import Any

import pytest
from eth_account import Account
from eth_utils import keccak
from web3 import Web3

from conftest import (
    ANVIL_KEYS,
    deploy_contract,
    expect_revert,
    hash_order_offchain,
    send_tx,
    sign_order,
    warp_to,
)

ZERO_BYTES32 = b"\x00" * 32
MAX_UINT256 = (1 << 256) - 1
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
SECP256K1_HALF_N = SECP256K1_N // 2


@pytest.fixture()
def exchange_env(w3: Web3, accounts: list[str]) -> dict[str, Any]:
    deployer = accounts[0]
    buyer = accounts[1]
    seller = accounts[2]
    buyer_key = ANVIL_KEYS[1]
    seller_key = ANVIL_KEYS[2]

    # Sanity-check deterministic key-to-account mapping.
    assert Account.from_key(buyer_key).address == buyer
    assert Account.from_key(seller_key).address == seller

    ctf = deploy_contract(w3, "ConditionalTokens", sender=deployer)
    usdc = deploy_contract(w3, "MockERC20", "Test USDC", "USDC", 6, sender=deployer)
    registry = deploy_contract(w3, "MockMarketRegistry", sender=deployer)
    exchange = deploy_contract(
        w3,
        "BinaryCLOBExchange",
        usdc.address,
        ctf.address,
        registry.address,
        sender=deployer,
    )

    market_id = keccak(b"btc-5m")
    question_id = keccak(b"question")
    send_tx(w3, ctf.functions.prepareCondition(deployer, question_id, 2), sender=deployer)
    condition_id = ctf.functions.getConditionId(deployer, question_id, 2).call()
    yes_col = ctf.functions.getCollectionId(ZERO_BYTES32, condition_id, 1).call()
    no_col = ctf.functions.getCollectionId(ZERO_BYTES32, condition_id, 2).call()
    yes_token = ctf.functions.getPositionId(usdc.address, yes_col).call()
    no_token = ctf.functions.getPositionId(usdc.address, no_col).call()

    now = int(w3.eth.get_block("latest")["timestamp"])
    send_tx(
        w3,
        registry.functions.setMarket(market_id, yes_token, no_token, now + 86_400),
        sender=deployer,
    )

    # Fund buyer with 1,000 USDC and seller with 100 complete YES/NO shares.
    send_tx(w3, usdc.functions.mint(buyer, 1_000_000_000), sender=deployer)
    send_tx(w3, usdc.functions.mint(seller, 100_000_000), sender=deployer)
    send_tx(w3, usdc.functions.approve(ctf.address, 100_000_000), sender=seller)
    send_tx(
        w3,
        ctf.functions.splitPosition(
            usdc.address, ZERO_BYTES32, condition_id, [1, 2], 100_000_000
        ),
        sender=seller,
    )
    send_tx(w3, ctf.functions.setApprovalForAll(exchange.address, True), sender=seller)
    send_tx(w3, usdc.functions.approve(exchange.address, MAX_UINT256), sender=buyer)

    def make_buy(**overrides: Any) -> dict[str, Any]:
        ts = int(w3.eth.get_block("latest")["timestamp"])
        order = {
            "maker": buyer,
            "marketId": market_id,
            "tokenId": yes_token,
            "isBuy": True,
            "makerAmount": 50_000_000,
            "takerAmount": 100_000_000,
            "salt": 1,
            "expiry": ts + 86_400,
        }
        order.update(overrides)
        return order

    def make_sell(**overrides: Any) -> dict[str, Any]:
        ts = int(w3.eth.get_block("latest")["timestamp"])
        order = {
            "maker": seller,
            "marketId": market_id,
            "tokenId": yes_token,
            "isBuy": False,
            "makerAmount": 100_000_000,
            "takerAmount": 50_000_000,
            "salt": 2,
            "expiry": ts + 86_400,
        }
        order.update(overrides)
        return order

    return {
        "w3": w3,
        "deployer": deployer,
        "buyer": buyer,
        "seller": seller,
        "buyer_key": buyer_key,
        "seller_key": seller_key,
        "ctf": ctf,
        "usdc": usdc,
        "registry": registry,
        "exchange": exchange,
        "market_id": market_id,
        "yes_token": yes_token,
        "no_token": no_token,
        "make_buy": make_buy,
        "make_sell": make_sell,
    }


def test_exchange_constants_and_immutables(exchange_env: dict[str, Any]) -> None:
    exchange = exchange_env["exchange"]
    assert exchange.functions.settlementVersion().call() == 3
    assert exchange.functions.MIN_ORDER_NOTIONAL().call() == 10_000
    assert exchange.functions.TAKER_FEE_BPS().call() == 200
    assert exchange.functions.feeCollector().call() == exchange_env["deployer"]
    assert exchange.functions.collateral().call() == exchange_env["usdc"].address
    assert exchange.functions.conditionalTokens().call() == exchange_env["ctf"].address
    assert exchange.functions.marketRegistry().call() == exchange_env["registry"].address


def test_hash_order_matches_offchain_eip712(exchange_env: dict[str, Any]) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    chain_id = w3.eth.chain_id

    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()

    assert exchange.functions.hashOrder(buy).call() == hash_order_offchain(
        buy, exchange.address, chain_id=chain_id
    )
    assert exchange.functions.hashOrder(sell).call() == hash_order_offchain(
        sell, exchange.address, chain_id=chain_id
    )


def test_quote_taker_fee_matches_predict_formula(exchange_env: dict[str, Any]) -> None:
    exchange = exchange_env["exchange"]

    # Buy taker: 2% * min(20, 80) = 0.40 USDC -> 0.40 / 0.20 = 2.00 outcome shares
    assert exchange.functions.quoteTakerFee(100_000_000, 20_000_000, True).call() == [
        400_000,
        2_000_000,
    ]
    # Sell taker: 0.40 USDC fee, 0 token fee
    assert exchange.functions.quoteTakerFee(100_000_000, 20_000_000, False).call() == [
        400_000,
        0,
    ]
    # Guard edge cases
    assert exchange.functions.quoteTakerFee(0, 10_000, True).call() == [0, 0]
    assert exchange.functions.quoteTakerFee(10_000, 10_001, True).call() == [0, 0]


def test_match_orders_settles_at_resting_sell_price_with_usdc_fee(
    exchange_env: dict[str, Any]
) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    usdc = exchange_env["usdc"]
    ctf = exchange_env["ctf"]
    buyer = exchange_env["buyer"]
    seller = exchange_env["seller"]
    fee_collector = exchange_env["deployer"]
    yes_token = exchange_env["yes_token"]

    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    buyer_before = usdc.functions.balanceOf(buyer).call()
    receipt = send_tx(
        w3,
        exchange.functions.matchOrders(buy, buy_sig, sell, sell_sig, 40_000_000, False),
    )

    # 40 shares at 50c = 20 USDC; 200 bps * min(20, 20) = 0.40 USDC fee to feeCollector.
    assert usdc.functions.balanceOf(buyer).call() == buyer_before - 20_000_000
    assert usdc.functions.balanceOf(seller).call() == 19_600_000
    assert usdc.functions.balanceOf(fee_collector).call() == 400_000
    assert ctf.functions.balanceOf(buyer, yes_token).call() == 40_000_000

    buy_hash = exchange.functions.hashOrder(buy).call()
    sell_hash = exchange.functions.hashOrder(sell).call()
    assert exchange.functions.filled(buy_hash).call() == 40_000_000
    assert exchange.functions.filled(sell_hash).call() == 40_000_000

    matched_logs = exchange.events.OrdersMatched().process_receipt(receipt)
    assert len(matched_logs) == 1
    assert matched_logs[0]["args"]["buyHash"] == buy_hash
    assert matched_logs[0]["args"]["sellHash"] == sell_hash
    assert matched_logs[0]["args"]["marketId"] == exchange_env["market_id"]
    assert matched_logs[0]["args"]["tokenId"] == yes_token
    assert matched_logs[0]["args"]["tokenAmount"] == 40_000_000
    assert matched_logs[0]["args"]["collateralAmount"] == 20_000_000
    assert matched_logs[0]["args"]["buyer"] == buyer
    assert matched_logs[0]["args"]["seller"] == seller

    fee_logs = exchange.events.FeeCharged().process_receipt(receipt)
    assert len(fee_logs) == 1
    assert fee_logs[0]["args"]["taker"] == seller
    assert fee_logs[0]["args"]["takerIsBuy"] is False
    assert fee_logs[0]["args"]["feeAmount"] == 400_000
    assert fee_logs[0]["args"]["feeTokenId"] == 0
    assert fee_logs[0]["args"]["feeCollector"] == fee_collector


def test_match_orders_at_price_buy_taker_pays_fee_in_outcome_tokens(
    exchange_env: dict[str, Any]
) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    usdc = exchange_env["usdc"]
    ctf = exchange_env["ctf"]
    buyer = exchange_env["buyer"]
    seller = exchange_env["seller"]
    fee_collector = exchange_env["deployer"]
    yes_token = exchange_env["yes_token"]

    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    receipt = send_tx(
        w3,
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 40_000_000, 20_000_000, True
        ),
    )

    # 2% * min(0.50, 0.50) * 40 = 0.40 USDC = 0.80 shares (800_000).
    assert usdc.functions.balanceOf(buyer).call() == 1_000_000_000 - 20_000_000
    assert usdc.functions.balanceOf(seller).call() == 20_000_000
    assert ctf.functions.balanceOf(buyer, yes_token).call() == 39_200_000
    assert ctf.functions.balanceOf(fee_collector, yes_token).call() == 800_000

    fee_logs = exchange.events.FeeCharged().process_receipt(receipt)
    assert len(fee_logs) == 1
    assert fee_logs[0]["args"]["taker"] == buyer
    assert fee_logs[0]["args"]["takerIsBuy"] is True
    assert fee_logs[0]["args"]["feeAmount"] == 800_000
    assert fee_logs[0]["args"]["feeTokenId"] == yes_token
    assert fee_logs[0]["args"]["feeCollector"] == fee_collector


def test_fractional_share_fill_settles_exact_usdc_atoms(
    exchange_env: dict[str, Any]
) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    usdc = exchange_env["usdc"]
    ctf = exchange_env["ctf"]
    buyer = exchange_env["buyer"]
    seller = exchange_env["seller"]
    yes_token = exchange_env["yes_token"]

    # 0.125 shares at 48c = 60,000 USDC atoms.
    buy = exchange_env["make_buy"](makerAmount=60_000, takerAmount=125_000)
    sell = exchange_env["make_sell"](makerAmount=125_000, takerAmount=60_000)
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    buyer_usdc_before = usdc.functions.balanceOf(buyer).call()
    seller_usdc_before = usdc.functions.balanceOf(seller).call()

    send_tx(
        w3,
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 125_000, 60_000, False
        ),
    )

    # 2% * min(60_000, 65_000) = 1_200 fee -> seller nets 58_800.
    assert usdc.functions.balanceOf(buyer).call() == buyer_usdc_before - 60_000
    assert usdc.functions.balanceOf(seller).call() == seller_usdc_before + 58_800
    assert usdc.functions.balanceOf(exchange_env["deployer"]).call() == 1_200
    assert ctf.functions.balanceOf(buyer, yes_token).call() == 125_000
    assert ctf.functions.balanceOf(seller, yes_token).call() == 100_000_000 - 125_000
    assert exchange.functions.filled(exchange.functions.hashOrder(buy).call()).call() == 125_000
    assert exchange.functions.filled(exchange.functions.hashOrder(sell).call()).call() == 125_000


def test_maker_price_multi_level_sell_and_events(exchange_env: dict[str, Any]) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    usdc = exchange_env["usdc"]
    ctf = exchange_env["ctf"]
    buyer = exchange_env["buyer"]
    seller = exchange_env["seller"]
    yes_token = exchange_env["yes_token"]

    # Seller offers 5 shares down to 45c (min 2.25 USDC).
    sell = exchange_env["make_sell"](makerAmount=5_000_000, takerAmount=2_250_000)
    # Resting bid 1: 2 shares at 48c = 960,000 USDC.
    bid1 = exchange_env["make_buy"](salt=1, makerAmount=960_000, takerAmount=2_000_000)
    # Resting bid 2: 3 shares at 45c = 1,350,000 USDC.
    bid2 = exchange_env["make_buy"](salt=3, makerAmount=1_350_000, takerAmount=3_000_000)

    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])
    bid1_sig = sign_order(bid1, exchange.address, exchange_env["buyer_key"])
    bid2_sig = sign_order(bid2, exchange.address, exchange_env["buyer_key"])

    rcpt1 = send_tx(
        w3,
        exchange.functions.matchOrdersAtPrice(
            bid1, bid1_sig, sell, sell_sig, 2_000_000, 960_000, False
        ),
    )
    rcpt2 = send_tx(
        w3,
        exchange.functions.matchOrdersAtPrice(
            bid2, bid2_sig, sell, sell_sig, 3_000_000, 1_350_000, False
        ),
    )

    # Gross USDC = 960_000 + 1_350_000 = 2_310_000.
    # Fees = 2% * 960_000 (19_200) + 2% * 1_350_000 (27_000) = 46_200.
    # Seller net = 2_310_000 - 46_200 = 2_263_800.
    assert usdc.functions.balanceOf(seller).call() == 2_263_800
    assert usdc.functions.balanceOf(buyer).call() == 1_000_000_000 - 2_310_000
    assert usdc.functions.balanceOf(exchange_env["deployer"]).call() == 46_200
    assert ctf.functions.balanceOf(buyer, yes_token).call() == 5_000_000
    assert exchange.functions.filled(exchange.functions.hashOrder(sell).call()).call() == 5_000_000

    logs1 = exchange.events.OrdersMatched().process_receipt(rcpt1)
    logs2 = exchange.events.OrdersMatched().process_receipt(rcpt2)
    assert len(logs1) == 1 and len(logs2) == 1
    assert logs1[0]["args"]["tokenAmount"] == 2_000_000
    assert logs1[0]["args"]["collateralAmount"] == 960_000
    assert logs2[0]["args"]["tokenAmount"] == 3_000_000
    assert logs2[0]["args"]["collateralAmount"] == 1_350_000


def test_pre_open_round_matches_before_start_and_rejects_at_or_after_start(
    exchange_env: dict[str, Any]
) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    ctf = exchange_env["ctf"]
    registry = exchange_env["registry"]
    buyer = exchange_env["buyer"]
    market_id = exchange_env["market_id"]
    yes_token = exchange_env["yes_token"]
    no_token = exchange_env["no_token"]

    now = int(w3.eth.get_block("latest")["timestamp"])
    start_at = now + 60
    cutoff_at = start_at + 300
    send_tx(
        w3,
        registry.functions.setPreOpenMarket(
            market_id, yes_token, no_token, start_at, cutoff_at
        ),
    )

    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    # Before startAt, pre-open (status == 1) matches cleanly.
    send_tx(
        w3,
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 10_000_000, 5_000_000, False
        ),
    )
    assert ctf.functions.balanceOf(buyer, yes_token).call() == 10_000_000

    # At or after startAt while still status == 1 (CREATED), matching must revert.
    warp_to(w3, start_at)
    assert registry.functions.statuses(market_id).call() == 1
    assert registry.functions.starts(market_id).call() == start_at

    with expect_revert("InvalidOrder"):
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 10_000_000, 5_000_000, False
        ).transact({"from": exchange_env["deployer"]})


def test_rejects_matches_at_or_after_cutoff(exchange_env: dict[str, Any]) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    registry = exchange_env["registry"]
    market_id = exchange_env["market_id"]
    yes_token = exchange_env["yes_token"]
    no_token = exchange_env["no_token"]

    now = int(w3.eth.get_block("latest")["timestamp"])
    cutoff_at = now + 120
    send_tx(
        w3,
        registry.functions.setMarket(market_id, yes_token, no_token, cutoff_at),
    )

    buy = exchange_env["make_buy"](expiry=cutoff_at + 3_600)
    sell = exchange_env["make_sell"](expiry=cutoff_at + 3_600)
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    warp_to(w3, cutoff_at)
    with expect_revert("InvalidOrder"):
        exchange.functions.matchOrders(
            buy, buy_sig, sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})


def test_rejects_orders_below_one_cent_notional(exchange_env: dict[str, Any]) -> None:
    exchange = exchange_env["exchange"]
    buy = exchange_env["make_buy"](makerAmount=9_999, takerAmount=20_000)
    sell = exchange_env["make_sell"](makerAmount=20_000, takerAmount=9_999)
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    with expect_revert("InvalidOrder"):
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 20_000, 9_999, False
        ).transact({"from": exchange_env["deployer"]})


def test_rejects_non_crossing_prices_and_out_of_bounds_collateral(
    exchange_env: dict[str, Any]
) -> None:
    exchange = exchange_env["exchange"]
    ctf = exchange_env["ctf"]
    buyer = exchange_env["buyer"]
    yes_token = exchange_env["yes_token"]

    # Non-crossing: buyer bids 40c, seller asks 50c.
    low_buy = exchange_env["make_buy"](makerAmount=40_000_000)
    sell = exchange_env["make_sell"]()
    low_buy_sig = sign_order(low_buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    with expect_revert("PriceNotCrossed"):
        exchange.functions.matchOrders(
            low_buy, low_buy_sig, sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})

    # Crossing range: buyer bids 60c, seller asks 50c; 10 shares must settle in [5e6, 6e6].
    wide_buy = exchange_env["make_buy"](makerAmount=60_000_000)
    wide_buy_sig = sign_order(wide_buy, exchange.address, exchange_env["buyer_key"])

    with expect_revert("PriceNotCrossed"):
        exchange.functions.matchOrdersAtPrice(
            wide_buy, wide_buy_sig, sell, sell_sig, 10_000_000, 5_000_000 - 1, False
        ).transact({"from": exchange_env["deployer"]})

    with expect_revert("PriceNotCrossed"):
        exchange.functions.matchOrdersAtPrice(
            wide_buy, wide_buy_sig, sell, sell_sig, 10_000_000, 6_000_000 + 1, False
        ).transact({"from": exchange_env["deployer"]})

    assert exchange.functions.filled(exchange.functions.hashOrder(wide_buy).call()).call() == 0
    assert ctf.functions.balanceOf(buyer, yes_token).call() == 0


def test_rejects_overfill(exchange_env: dict[str, Any]) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    send_tx(
        w3,
        exchange.functions.matchOrders(buy, buy_sig, sell, sell_sig, 100_000_000, False),
    )

    with expect_revert("Overfill"):
        exchange.functions.matchOrders(
            buy, buy_sig, sell, sell_sig, 1, False
        ).transact({"from": exchange_env["deployer"]})

    with expect_revert("Overfill"):
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 1_000_000, 500_000, False
        ).transact({"from": exchange_env["deployer"]})


def test_rejects_expired_orders(exchange_env: dict[str, Any]) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    now = int(w3.eth.get_block("latest")["timestamp"])

    buy = exchange_env["make_buy"](expiry=now)
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    with expect_revert("Expired"):
        exchange.functions.matchOrders(
            buy, buy_sig, sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})


def test_cancel_order_maker_only_and_prevents_fill(
    exchange_env: dict[str, Any]
) -> None:
    w3 = exchange_env["w3"]
    exchange = exchange_env["exchange"]
    buyer = exchange_env["buyer"]
    seller = exchange_env["seller"]

    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    # Non-maker cannot cancel
    with expect_revert("InvalidOrder"):
        exchange.functions.cancelOrder(buy).transact({"from": seller})

    buy_hash = exchange.functions.hashOrder(buy).call()
    assert exchange.functions.cancelled(buy_hash).call() is False

    rcpt = send_tx(w3, exchange.functions.cancelOrder(buy), sender=buyer)
    assert exchange.functions.cancelled(buy_hash).call() is True

    cancel_logs = exchange.events.OrderCancelled().process_receipt(rcpt)
    assert len(cancel_logs) == 1
    assert cancel_logs[0]["args"]["orderHash"] == buy_hash
    assert cancel_logs[0]["args"]["maker"] == buyer

    # Cancelled order cannot be filled via matchOrders or matchOrdersAtPrice
    with expect_revert("Overfill"):
        exchange.functions.matchOrders(
            buy, buy_sig, sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})
    with expect_revert("Overfill"):
        exchange.functions.matchOrdersAtPrice(
            buy, buy_sig, sell, sell_sig, 10_000_000, 5_000_000, False
        ).transact({"from": exchange_env["deployer"]})


def test_rejects_bad_wrong_signer_and_malleable_high_s_signatures(
    exchange_env: dict[str, Any]
) -> None:
    exchange = exchange_env["exchange"]
    buy = exchange_env["make_buy"]()
    sell = exchange_env["make_sell"]()
    buy_sig = sign_order(buy, exchange.address, exchange_env["buyer_key"])
    sell_sig = sign_order(sell, exchange.address, exchange_env["seller_key"])

    # Wrong signer (seller's signature passed as buy signature)
    with expect_revert("InvalidSignature"):
        exchange.functions.matchOrdersAtPrice(
            buy, sell_sig, sell, sell_sig, 10_000_000, 5_000_000, False
        ).transact({"from": exchange_env["deployer"]})

    # Truncated signature (64 bytes instead of 65)
    with expect_revert("InvalidSignature"):
        exchange.functions.matchOrders(
            buy, buy_sig[:64], sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})

    # Invalid recovery id v (26)
    bad_v_sig = buy_sig[:64] + bytes([26])
    with expect_revert("InvalidSignature"):
        exchange.functions.matchOrders(
            buy, bad_v_sig, sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})

    # Malleable high-s signature (EIP-2): s' = N - s (> N/2), v' = 55 - v.
    # Mathematically recovers the same buyer address, so rejection proves the low-s guard.
    r_bytes = buy_sig[0:32]
    s_val = int.from_bytes(buy_sig[32:64], "big")
    v_val = buy_sig[64]
    assert s_val <= SECP256K1_HALF_N
    high_s = SECP256K1_N - s_val
    assert high_s > SECP256K1_HALF_N
    flipped_v = 28 if v_val == 27 else 27
    malleable_sig = r_bytes + high_s.to_bytes(32, "big") + bytes([flipped_v])

    with expect_revert("InvalidSignature"):
        exchange.functions.matchOrders(
            buy, malleable_sig, sell, sell_sig, 10_000_000, False
        ).transact({"from": exchange_env["deployer"]})
