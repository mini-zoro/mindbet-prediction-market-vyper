"""Unit tests for LocalTwapAggregatorV3.vy, ChainlinkHistoricalPriceOracle.vy, and UniswapV3TwapOracle.vy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from web3 import Web3
from web3.exceptions import (
    ContractCustomError,
    ContractLogicError,
    ContractPanicError,
    Web3RPCError,
)


BUILD_DIR = Path(__file__).resolve().parent.parent / "contracts" / "build"
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

INT56_MIN = -(1 << 55)
INT56_MAX = (1 << 55) - 1
INT256_MAX = (1 << 255) - 1
UINT32_MAX = (1 << 32) - 1

REVERT_ERRORS = (
    ContractLogicError,
    ContractCustomError,
    ContractPanicError,
    Web3RPCError,
    ValueError,
)


def _addr(acct: Any) -> str:
    if isinstance(acct, str):
        return Web3.to_checksum_address(acct)
    if isinstance(acct, dict) and "address" in acct:
        return Web3.to_checksum_address(acct["address"])
    if hasattr(acct, "address"):
        return Web3.to_checksum_address(acct.address)
    raise TypeError(f"Unsupported account object: {type(acct)!r}")


def _load_artifact(name: str) -> dict[str, Any]:
    return json.loads((BUILD_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _deploy(w3: Web3, sender: str, name: str, *args: Any) -> Any:
    artifact = _load_artifact(name)
    contract_cls = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    tx_hash = contract_cls.constructor(*args).transact({"from": sender})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    assert receipt["status"] == 1, f"Deployment of {name} failed"
    return w3.eth.contract(address=receipt["contractAddress"], abi=artifact["abi"])


def _send(w3: Web3, sender: str, fn: Any) -> dict[str, Any]:
    tx_hash = fn.transact({"from": sender})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    assert receipt["status"] == 1, f"Transaction reverted: {fn}"
    return receipt


def _expect_revert_call(
    fn: Any, match: str | None = None, sender: str | None = None
) -> None:
    call_kwargs = {"from": sender} if sender else {}
    with pytest.raises(REVERT_ERRORS) as exc_info:
        fn.call(call_kwargs)
    if match is not None:
        assert match in str(exc_info.value), (
            f"Expected revert reason {match!r}, got: {exc_info.value}"
        )


def _expect_revert_tx(
    w3: Web3, sender: str, fn: Any, match: str | None = None
) -> None:
    try:
        tx_hash = fn.transact({"from": sender})
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    except REVERT_ERRORS as exc:
        if match is not None:
            assert match in str(exc), f"Expected revert reason {match!r}, got: {exc}"
        return
    assert receipt["status"] == 0, f"Expected tx to revert ({match!r}), but it succeeded"


def _now(w3: Web3) -> int:
    return int(w3.eth.get_block("latest")["timestamp"])


def _warp_to(w3: Web3, target_ts: int) -> None:
    current = _now(w3)
    if target_ts > current:
        w3.provider.make_request("evm_setNextBlockTimestamp", [int(target_ts)])
        w3.provider.make_request("evm_mine", [])


def _snapshot(w3: Web3) -> str:
    return w3.provider.make_request("evm_snapshot", [])["result"]


def _revert(w3: Web3, snap_id: str) -> None:
    w3.provider.make_request("evm_revert", [snap_id])


# ============================================================================
# LocalTwapAggregatorV3.vy
# ============================================================================


def test_local_twap_aggregator_metadata_and_empty_reverts(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    publisher = _addr(accounts[1])

    # Zero publisher rejected at deploy
    artifact = _load_artifact("LocalTwapAggregatorV3")
    contract_cls = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    _expect_revert_tx(w3, admin, contract_cls.constructor(ZERO_ADDRESS), "InvalidReport")

    feed = _deploy(w3, admin, "LocalTwapAggregatorV3", publisher)
    assert feed.functions.decimals().call() == 8
    assert feed.functions.version().call() == 1
    assert feed.functions.description().call() == "Binance spot BTCUSDT/ETHUSDT (demo feed)"
    assert feed.functions.publisher().call() == publisher
    assert feed.functions.latestRoundId().call() == 0

    _expect_revert_call(feed.functions.latestRoundData(), "No data present")
    _expect_revert_call(feed.functions.getRoundData(1), "No data present")


def test_local_twap_aggregator_publish_validation_and_events(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    publisher = _addr(accounts[1])
    attacker = _addr(accounts[2])

    feed = _deploy(w3, admin, "LocalTwapAggregatorV3", publisher)
    now = _now(w3)

    # Non-publisher cannot publish
    _expect_revert_tx(
        w3, attacker, feed.functions.publish(10**8, now), "UnauthorizedPublisher"
    )

    # Non-positive answers rejected
    _expect_revert_tx(w3, publisher, feed.functions.publish(0, now), "InvalidReport")
    _expect_revert_tx(
        w3, publisher, feed.functions.publish(-10**8, now), "InvalidReport"
    )

    # Zero timestamp and future timestamp rejected
    _expect_revert_tx(w3, publisher, feed.functions.publish(10**8, 0), "InvalidReport")
    _expect_revert_tx(
        w3, publisher, feed.functions.publish(10**8, now + 1000), "InvalidReport"
    )

    # Publish round 1 and verify AnswerUpdated event + round getters
    ts1 = now - 10
    answer1 = 68_250_123_456
    receipt1 = _send(w3, publisher, feed.functions.publish(answer1, ts1))
    events1 = feed.events.AnswerUpdated().process_receipt(receipt1)
    assert len(events1) == 1
    assert events1[0]["args"]["current"] == answer1
    assert events1[0]["args"]["roundId"] == 1
    assert events1[0]["args"]["updatedAt"] == ts1

    assert feed.functions.latestRoundId().call() == 1
    assert tuple(feed.functions.latestRoundData().call()) == (1, answer1, ts1, ts1, 1)
    assert tuple(feed.functions.getRoundData(1).call()) == (1, answer1, ts1, ts1, 1)

    # Non-monotonic timestamps (equal or older) rejected
    _expect_revert_tx(
        w3, publisher, feed.functions.publish(answer1 + 1, ts1), "NonMonotonicTimestamp"
    )
    _expect_revert_tx(
        w3,
        publisher,
        feed.functions.publish(answer1 + 1, ts1 - 1),
        "NonMonotonicTimestamp",
    )

    # Publish round 2 with strictly newer timestamp
    ts2 = _now(w3)
    answer2 = 68_251_123_456
    receipt2 = _send(w3, publisher, feed.functions.publish(answer2, ts2))
    events2 = feed.events.AnswerUpdated().process_receipt(receipt2)
    assert len(events2) == 1
    assert events2[0]["args"]["current"] == answer2
    assert events2[0]["args"]["roundId"] == 2
    assert events2[0]["args"]["updatedAt"] == ts2

    assert feed.functions.latestRoundId().call() == 2
    assert tuple(feed.functions.latestRoundData().call()) == (2, answer2, ts2, ts2, 2)
    assert tuple(feed.functions.getRoundData(1).call()) == (1, answer1, ts1, ts1, 1)
    assert tuple(feed.functions.getRoundData(2).call()) == (2, answer2, ts2, ts2, 2)

    # Unknown round reverts
    _expect_revert_call(feed.functions.getRoundData(99), "No data present")


# ============================================================================
# ChainlinkHistoricalPriceOracle.vy
# ============================================================================


def _setup_chainlink_env(
    w3: Web3,
    admin: str,
    *,
    decimals: int = 8,
    grace_period: int = 3600,
    max_search_rounds: int = 8,
    use_sequencer: bool = True,
) -> tuple[Any, Any | None, Any]:
    feed = _deploy(w3, admin, "MockAggregatorV3", decimals, "BTC / USD")
    if use_sequencer:
        sequencer = _deploy(w3, admin, "MockAggregatorV3", 0, "Base Sequencer Uptime")
        _send(w3, admin, sequencer.functions.setRound(1, 0, 1))
        seq_addr = sequencer.address
    else:
        sequencer = None
        seq_addr = ZERO_ADDRESS
    oracle = _deploy(
        w3,
        admin,
        "ChainlinkHistoricalPriceOracle",
        feed.address,
        seq_addr,
        grace_period,
        max_search_rounds,
    )
    return feed, sequencer, oracle


def test_chainlink_returns_latest_round_at_or_before_boundary(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin)
    boundary = _now(w3) - 1000

    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, boundary - 50))
    _send(w3, admin, feed.functions.setRound(2, 20_000_000_000, boundary + 50))
    _send(w3, admin, feed.functions.setRound(3, 25_000_000_000, boundary + 200))

    price_e18, observed_at, round_id = oracle.functions.readPrice(boundary, 100).call()
    assert price_e18 == 123_456_789_010_000_000_000
    assert observed_at == boundary - 50
    assert round_id == 1


def test_chainlink_exact_boundary_match(w3: Web3, accounts: list[Any]) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin)
    boundary = _now(w3) - 500

    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, boundary))
    price_e18, observed_at, round_id = oracle.functions.readPrice(boundary, 1).call()
    assert price_e18 == 123_456_789_010_000_000_000
    assert observed_at == boundary
    assert round_id == 1


def test_chainlink_rejects_stale_historical_round(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin)
    boundary = _now(w3) - 500

    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, boundary - 100))
    _expect_revert_call(oracle.functions.readPrice(boundary, 99), "StalePrice")


def test_chainlink_skips_missing_round_ids_within_gap_probing(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin, max_search_rounds=16)
    boundary = _now(w3) - 1000

    # Single missing round (round 2 absent)
    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, boundary - 50))
    _send(w3, admin, feed.functions.setRound(3, 25_000_000_000, boundary + 200))
    _send(w3, admin, feed.functions.setLatestRoundId(3))
    price_e18, observed_at, round_id = oracle.functions.readPrice(boundary, 100).call()
    assert round_id == 1
    assert observed_at == boundary - 50
    assert price_e18 == 123_456_789_010_000_000_000

    # Multi-round missing gap within MAX_MISSING_ROUND_GAP (8): rounds 2..7 missing
    feed2, _, oracle2 = _setup_chainlink_env(w3, admin, max_search_rounds=16)
    _send(w3, admin, feed2.functions.setRound(1, 50_000_000_000, boundary - 40))
    _send(w3, admin, feed2.functions.setRound(8, 51_000_000_000, boundary + 100))
    _send(w3, admin, feed2.functions.setRound(9, 52_000_000_000, boundary + 200))
    price2, obs2, rid2 = oracle2.functions.readPrice(boundary, 100).call()
    assert rid2 == 1
    assert obs2 == boundary - 40
    assert price2 == 500 * 10**18


def test_chainlink_rejects_when_search_limit_exceeded(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, limited = _setup_chainlink_env(w3, admin, max_search_rounds=1)
    boundary = _now(w3) - 1000

    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, boundary - 50))
    _send(w3, admin, feed.functions.setRound(2, 20_000_000_000, boundary + 50))
    _send(w3, admin, feed.functions.setRound(3, 25_000_000_000, boundary + 200))

    _expect_revert_call(limited.functions.readPrice(boundary, 100), "SearchLimitExceeded")


def test_chainlink_finds_daily_boundary_across_300_plus_newer_reports(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, wide_oracle = _setup_chainlink_env(w3, admin, max_search_rounds=64)

    # Populate 360 monotonically timestamped rounds; target round 50 has 310 newer reports
    t0 = _now(w3) - 20_000
    total_rounds = 360
    target_round = 50
    for i in range(1, total_rounds + 1):
        _send(w3, admin, feed.functions.setRound(i, i * 10**8, t0 + i * 10))

    target_ts = t0 + target_round * 10
    price_e18, observed_at, round_id = wide_oracle.functions.readPrice(target_ts, 1).call()
    assert round_id == target_round
    assert observed_at == target_ts
    assert price_e18 == target_round * 10**18


def test_chainlink_rejects_non_positive_answer(w3: Web3, accounts: list[Any]) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin)
    boundary = _now(w3) - 500

    _send(w3, admin, feed.functions.setRound(1, 0, boundary - 10))
    _expect_revert_call(oracle.functions.readPrice(boundary, 100), "InvalidPrice")

    _send(w3, admin, feed.functions.setRound(2, -100, boundary - 5))
    _expect_revert_call(oracle.functions.readPrice(boundary, 100), "InvalidPrice")


def test_chainlink_scales_high_precision_feed_down_to_e18(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin, decimals=20)
    boundary = _now(w3) - 500

    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901_234_567_890, boundary - 50))
    price_e18, observed_at, round_id = oracle.functions.readPrice(boundary, 100).call()
    assert price_e18 == 123_456_789_012_345_678
    assert observed_at == boundary - 50
    assert round_id == 1


def test_chainlink_rejects_price_scaling_overflow(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin, decimals=0)
    boundary = _now(w3) - 500

    _send(w3, admin, feed.functions.setRound(1, INT256_MAX, boundary - 50))
    _expect_revert_call(oracle.functions.readPrice(boundary, 100), "InvalidPrice")


def test_chainlink_sequencer_checks_and_zero_address_mode(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    feed, sequencer, oracle = _setup_chainlink_env(
        w3, admin, grace_period=3600, use_sequencer=True
    )
    assert sequencer is not None
    boundary = _now(w3) - 500
    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, boundary - 10))

    # Rejects when sequencer is down (answer == 1)
    _send(w3, admin, sequencer.functions.setRound(2, 1, _now(w3) - 100))
    _expect_revert_call(oracle.functions.readPrice(boundary, 100), "SequencerDown")

    # Rejects during grace period (block.timestamp - startedAt <= gracePeriod)
    _send(w3, admin, sequencer.functions.setRound(3, 0, _now(w3) - 10))
    _expect_revert_call(
        oracle.functions.readPrice(boundary, 100), "SequencerGracePeriodNotOver"
    )

    # Succeeds when sequencerUptimeFeed == ZERO_ADDRESS
    feed_no_seq, _, oracle_no_seq = _setup_chainlink_env(w3, admin, use_sequencer=False)
    _send(w3, admin, feed_no_seq.functions.setRound(1, 95_000 * 10**8, boundary - 10))
    price_e18, observed_at, round_id = oracle_no_seq.functions.readPrice(
        boundary, 100
    ).call()
    assert price_e18 == 95_000 * 10**18
    assert observed_at == boundary - 10
    assert round_id == 1


def test_chainlink_rejects_future_boundary(w3: Web3, accounts: list[Any]) -> None:
    admin = _addr(accounts[0])
    feed, _, oracle = _setup_chainlink_env(w3, admin)
    now = _now(w3)
    _send(w3, admin, feed.functions.setRound(1, 12_345_678_901, now - 10))

    _expect_revert_call(oracle.functions.readPrice(now + 100, 100), "InvalidConfiguration")


# ============================================================================
# UniswapV3TwapOracle.vy
# ============================================================================


def _deploy_twap(
    w3: Web3,
    admin: str,
    *,
    base_is_token0: bool = True,
    base_decimals: int = 6,
    quote_decimals: int = 6,
    min_window: int = 60,
    max_window: int = 300,
) -> tuple[Any, Any]:
    pool = _deploy(
        w3,
        admin,
        "MockUniswapV3Pool",
        Web3.to_checksum_address("0x0000000000000000000000000000000000000001"),
        Web3.to_checksum_address("0x0000000000000000000000000000000000000002"),
    )
    oracle = _deploy(
        w3,
        admin,
        "UniswapV3TwapOracle",
        pool.address,
        base_is_token0,
        base_decimals,
        quote_decimals,
        min_window,
        max_window,
    )
    return pool, oracle


def test_uniswap_twap_zero_positive_negative_and_direction(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    pool, oracle_t0 = _deploy_twap(
        w3, admin, base_is_token0=True, base_decimals=6, quote_decimals=6
    )
    oracle_t1 = _deploy(
        w3, admin, "UniswapV3TwapOracle", pool.address, False, 6, 6, 60, 300
    )
    boundary = _now(w3) - 100

    # Tick = 0 -> exact 1e18 for both directions
    _send(w3, admin, pool.functions.setObservation(0, 0, 0, 100))
    p0_t0, obs_t0, rid_t0 = oracle_t0.functions.readPrice(boundary, 60).call()
    p0_t1, obs_t1, rid_t1 = oracle_t1.functions.readPrice(boundary, 60).call()
    assert p0_t0 == 10**18
    assert p0_t1 == 10**18
    assert obs_t0 == boundary and obs_t1 == boundary
    assert rid_t0 == 0 and rid_t1 == 0

    # Positive tick (+1000 => cumulative delta = +60_000 over window 60)
    # 1.0001 ** 1000 ≈ 1.105165392606...
    _send(w3, admin, pool.functions.setObservation(0, 60_000, 0, 100))
    p_pos_t0, _, _ = oracle_t0.functions.readPrice(boundary, 60).call()
    p_pos_t1, _, _ = oracle_t1.functions.readPrice(boundary, 60).call()
    assert p_pos_t0 > 10**18
    assert p_pos_t1 < 10**18
    # baseIsToken0=True and baseIsToken0=False are reciprocals (product ≈ 1e36)
    product_pos = p_pos_t0 * p_pos_t1
    assert abs(product_pos - 10**36) <= 10**24

    # Negative tick (-1000 => cumulative delta = -60_000 over window 60)
    _send(w3, admin, pool.functions.setObservation(0, -60_000, 0, 100))
    p_neg_t0, _, _ = oracle_t0.functions.readPrice(boundary, 60).call()
    p_neg_t1, _, _ = oracle_t1.functions.readPrice(boundary, 60).call()
    assert p_neg_t0 < 10**18
    assert p_neg_t1 > 10**18
    # Symmetric: tick -1000 with baseIsToken0=True equals tick +1000 with baseIsToken0=False
    assert abs(p_neg_t0 - p_pos_t1) <= 10**6
    assert abs(p_neg_t1 - p_pos_t0) <= 10**6


def test_uniswap_twap_delayed_read_uses_fixed_boundary(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    pool, oracle = _deploy_twap(
        w3, admin, base_is_token0=True, base_decimals=18, quote_decimals=6
    )
    _send(w3, admin, pool.functions.setObservation(0, 600, 0, 100))

    boundary = _now(w3) + 100

    # Set exact expected offsets first, then warp to the exact timestamp
    target1 = boundary + 5
    elapsed1 = target1 - boundary
    _send(w3, admin, pool.functions.setExpectedOffsets(elapsed1 + 60, elapsed1))
    _warp_to(w3, target1)
    first_price, obs1, _ = oracle.functions.readPrice(boundary, 60).call()
    assert obs1 == boundary
    assert first_price > 0

    target2 = boundary + 125
    elapsed2 = target2 - boundary
    _send(w3, admin, pool.functions.setExpectedOffsets(elapsed2 + 60, elapsed2))
    _warp_to(w3, target2)
    second_price, obs2, _ = oracle.functions.readPrice(boundary, 60).call()
    assert second_price == first_price
    assert obs2 == boundary


def test_uniswap_twap_int56_wrapping_subtraction(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    pool, oracle = _deploy_twap(w3, admin, base_is_token0=True)
    boundary = _now(w3) - 100

    # Baseline delta = +60 (mean tick = +1)
    _send(w3, admin, pool.functions.setObservation(0, 60, 0, 100))
    expected_pos, _, _ = oracle.functions.readPrice(boundary, 60).call()

    # Positive wrap across INT56_MAX -> INT56_MIN:
    # (INT56_MIN + 49) - (INT56_MAX - 10) mod 2^56 == +60
    _send(w3, admin, pool.functions.setObservation(INT56_MAX - 10, INT56_MIN + 49, 0, 100))
    wrapped_pos, _, _ = oracle.functions.readPrice(boundary, 60).call()
    assert wrapped_pos == expected_pos

    # Baseline delta = -60 (mean tick = -1)
    _send(w3, admin, pool.functions.setObservation(0, -60, 0, 100))
    expected_neg, _, _ = oracle.functions.readPrice(boundary, 60).call()

    # Negative wrap across INT56_MIN -> INT56_MAX:
    # (INT56_MAX - 49) - (INT56_MIN + 10) mod 2^56 == -60
    _send(w3, admin, pool.functions.setObservation(INT56_MIN + 10, INT56_MAX - 49, 0, 100))
    wrapped_neg, _, _ = oracle.functions.readPrice(boundary, 60).call()
    assert wrapped_neg == expected_neg


def test_uniswap_twap_negative_division_floors_toward_neg_infinity(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    pool, oracle = _deploy_twap(w3, admin, base_is_token0=True)
    boundary = _now(w3) - 100

    # delta = -1 over window = 60 -> floors to tick -1 (same as delta = -60)
    _send(w3, admin, pool.functions.setObservation(0, -1, 0, 100))
    floored_price, _, _ = oracle.functions.readPrice(boundary, 60).call()

    _send(w3, admin, pool.functions.setObservation(0, -60, 0, 100))
    tick_minus_one_price, _, _ = oracle.functions.readPrice(boundary, 60).call()

    assert floored_price == tick_minus_one_price
    assert floored_price < 10**18

    # delta = -61 over window = 60 -> floors to tick -2 (same as delta = -120)
    _send(w3, admin, pool.functions.setObservation(0, -61, 0, 100))
    floored_minus_two, _, _ = oracle.functions.readPrice(boundary, 60).call()

    _send(w3, admin, pool.functions.setObservation(0, -120, 0, 100))
    tick_minus_two_price, _, _ = oracle.functions.readPrice(boundary, 60).call()
    assert floored_minus_two == tick_minus_two_price
    assert floored_minus_two < tick_minus_one_price


def test_uniswap_twap_window_and_boundary_validation(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    pool, oracle = _deploy_twap(
        w3, admin, base_is_token0=True, min_window=60, max_window=300
    )
    _send(w3, admin, pool.functions.setObservation(0, 0, 0, 100))
    now = _now(w3)
    boundary = now - 100

    # Window below minWindow
    _expect_revert_call(oracle.functions.readPrice(boundary, 30), "InvalidWindow")
    # Window above maxWindow
    _expect_revert_call(oracle.functions.readPrice(boundary, 301), "InvalidWindow")
    # Future boundary
    _expect_revert_call(oracle.functions.readPrice(now + 100, 60), "InvalidWindow")

    # Elapsed offset exceeding uint32 - window (use snapshot/revert to avoid shifting Anvil clock)
    snap = _snapshot(w3)
    try:
        _warp_to(w3, boundary + UINT32_MAX - 59)
        _expect_revert_call(oracle.functions.readPrice(boundary, 60), "InvalidWindow")
    finally:
        _revert(w3, snap)
