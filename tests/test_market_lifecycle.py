"""Unit and integration tests for MarketFactory.vy and MarketController.vy."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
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
ZERO_BYTES32 = b"\x00" * 32

STATUS_NONE = 0
STATUS_CREATED = 1
STATUS_OPEN = 2
STATUS_RESOLVED = 3
STATUS_INVALID = 4

ORACLE_UNISWAP_V3_TWAP = 0
ORACLE_CHAINLINK_FEED = 1

REVERT_ERRORS = (
    ContractLogicError,
    ContractCustomError,
    ContractPanicError,
    Web3RPCError,
    ValueError,
)

MARKET_FIELDS = (
    "id",
    "asset",
    "duration",
    "twapWindow",
    "oracleType",
    "oracleConfig",
    "startAt",
    "closeAt",
    "cutoffAt",
    "oracle",
    "questionId",
    "conditionId",
    "yesPositionId",
    "noPositionId",
    "openingPriceE18",
    "closingPriceE18",
    "openingObservedAt",
    "openingRoundId",
    "closingObservedAt",
    "closingRoundId",
    "yesPayout",
    "status",
)


def _addr(acct: Any) -> str:
    if isinstance(acct, str):
        return Web3.to_checksum_address(acct)
    if isinstance(acct, dict) and "address" in acct:
        return Web3.to_checksum_address(acct["address"])
    if hasattr(acct, "address"):
        return Web3.to_checksum_address(acct.address)
    raise TypeError(f"Unsupported account object: {type(acct)!r}")


def _b32(label: str) -> bytes:
    raw = label.encode("utf-8")
    assert len(raw) <= 32
    return raw.ljust(32, b"\x00")


def _keccak(text: str) -> bytes:
    return bytes(Web3.keccak(text=text))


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


def _expect_revert_call(fn: Any, match: str | None = None, sender: str | None = None) -> None:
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


def _decode_market(raw: tuple[Any, ...]) -> SimpleNamespace:
    return SimpleNamespace(**dict(zip(MARKET_FIELDS, raw)))


def _setup_core(w3: Web3, admin: str) -> SimpleNamespace:
    ctf = _deploy(w3, admin, "ConditionalTokens")
    usdc = _deploy(w3, admin, "MockERC20", "Test USDC", "USDC", 6)
    oracle = _deploy(w3, admin, "MockHistoricalOracle")
    factory = _deploy(w3, admin, "MarketFactory", ctf.address, usdc.address)
    controller = _deploy(w3, admin, "MarketController", ctf.address, factory.address)
    _send(w3, admin, factory.functions.setController(controller.address))
    return SimpleNamespace(
        ctf=ctf,
        usdc=usdc,
        oracle=oracle,
        factory=factory,
        controller=controller,
    )


def _create_default_market(
    w3: Web3,
    env: SimpleNamespace,
    admin: str,
    tag: str,
    *,
    duration: int = 300,
    oracle_type: int = ORACLE_UNISWAP_V3_TWAP,
    oracle_config: int = 60,
    open_price: int = 100 * 10**18,
    close_price: int = 100 * 10**18,
) -> SimpleNamespace:
    market_id = _keccak(f"market-{tag}")
    question_id = _keccak(f"question-{tag}")
    start = _now(w3) + 100
    close = start + duration
    _send(w3, admin, env.oracle.functions.setPrice(start, open_price))
    _send(w3, admin, env.oracle.functions.setPrice(close, close_price))
    _send(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id,
            _b32("BTC"),
            duration,
            oracle_type,
            oracle_config,
            start,
            close,
            env.oracle.address,
            question_id,
        ),
    )
    market = _decode_market(env.factory.functions.getMarket(market_id).call())
    return SimpleNamespace(
        market_id=market_id,
        question_id=question_id,
        start=start,
        close=close,
        market=market,
    )


def test_factory_lifecycle_version_and_set_controller(w3: Web3, accounts: list[Any]) -> None:
    admin = _addr(accounts[0])
    other = _addr(accounts[1])

    ctf = _deploy(w3, admin, "ConditionalTokens")
    usdc = _deploy(w3, admin, "MockERC20", "Test USDC", "USDC", 6)
    factory = _deploy(w3, admin, "MarketFactory", ctf.address, usdc.address)
    controller = _deploy(w3, admin, "MarketController", ctf.address, factory.address)

    assert factory.functions.lifecycleVersion().call() == 2
    assert factory.functions.admin().call() == admin
    assert factory.functions.conditionalTokens().call() == ctf.address
    assert factory.functions.collateral().call() == usdc.address
    assert factory.functions.controller().call() == ZERO_ADDRESS

    # Non-admin cannot set controller
    _expect_revert_tx(
        w3, other, factory.functions.setController(controller.address), "Unauthorized"
    )
    # Zero controller address rejected
    _expect_revert_tx(
        w3, admin, factory.functions.setController(ZERO_ADDRESS), "Unauthorized"
    )

    # Admin sets controller once
    _send(w3, admin, factory.functions.setController(controller.address))
    assert factory.functions.controller().call() == controller.address

    # Controller cannot be set a second time
    _expect_revert_tx(
        w3, admin, factory.functions.setController(other), "Unauthorized"
    )


def test_create_market_validation_checks(w3: Web3, accounts: list[Any]) -> None:
    admin = _addr(accounts[0])
    other = _addr(accounts[1])
    env = _setup_core(w3, admin)

    start = _now(w3) + 120
    close = start + 300
    market_id = _keccak("validate-market-1")
    question_id = _keccak("validate-question-1")
    btc = _b32("BTC")

    # Unknown market queries revert
    _expect_revert_call(env.factory.functions.getMarket(market_id), "UnknownMarket")
    _expect_revert_call(env.factory.functions.getTradeConfig(market_id), "UnknownMarket")

    # Zero IDs and zero oracle rejected
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            ZERO_BYTES32, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, ZERO_BYTES32, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, close, env.oracle.address, ZERO_BYTES32
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, close, ZERO_ADDRESS, question_id
        ),
        "InvalidMarket",
    )

    # Bad durations / timestamps rejected
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 0, ORACLE_UNISWAP_V3_TWAP, 60, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, start, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, start + 600, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, 0, 300, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )

    # Zero oracleConfig and invalid oracleType (> 1) rejected
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 0, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, 2, 60, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )

    # Non-admin rejected
    _expect_revert_tx(
        w3,
        other,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )

    # TWAP oracle rejects oracleConfig > duration
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 301, start, close, env.oracle.address, question_id
        ),
        "InvalidMarket",
    )

    # Valid TWAP market creation succeeds and sets twapWindow == oracleConfig
    _send(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id, btc, 300, ORACLE_UNISWAP_V3_TWAP, 60, start, close, env.oracle.address, question_id
        ),
    )
    twap_market = _decode_market(env.factory.functions.getMarket(market_id).call())
    assert twap_market.status == STATUS_CREATED
    assert twap_market.oracleType == ORACLE_UNISWAP_V3_TWAP
    assert twap_market.twapWindow == 60
    assert twap_market.oracleConfig == 60
    assert twap_market.cutoffAt == close

    # Duplicate marketId rejected
    _expect_revert_tx(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_id,
            btc,
            300,
            ORACLE_UNISWAP_V3_TWAP,
            60,
            start,
            close,
            env.oracle.address,
            _keccak("validate-question-dup"),
        ),
        "InvalidMarket",
    )

    # Chainlink oracle allows oracleConfig (maxAge=3600) > duration (300) and stores twapWindow == 0
    cl_market_id = _keccak("validate-market-chainlink")
    cl_question_id = _keccak("validate-question-chainlink")
    _send(
        w3,
        admin,
        env.factory.functions.createMarket(
            cl_market_id,
            btc,
            300,
            ORACLE_CHAINLINK_FEED,
            3600,
            start,
            close,
            env.oracle.address,
            cl_question_id,
        ),
    )
    cl_market = _decode_market(env.factory.functions.getMarket(cl_market_id).call())
    assert cl_market.status == STATUS_CREATED
    assert cl_market.oracleType == ORACLE_CHAINLINK_FEED
    assert cl_market.twapWindow == 0
    assert cl_market.oracleConfig == 3600

    # getTradeConfig returns matching tuple
    status, cfg_start, cfg_cutoff, yes_id, no_id = (
        env.factory.functions.getTradeConfig(cl_market_id).call()
    )
    assert (status, cfg_start, cfg_cutoff, yes_id, no_id) == (
        STATUS_CREATED,
        start,
        close,
        cl_market.yesPositionId,
        cl_market.noPositionId,
    )


def test_open_at_start_and_equal_closing_price_resolves_yes(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    alice = _addr(accounts[1])
    env = _setup_core(w3, admin)
    m = _create_default_market(
        w3,
        env,
        admin,
        "equal-yes",
        open_price=100 * 10**18,
        close_price=100 * 10**18,
    )

    # Alice splits 100 USDC before open
    amount = 100 * 10**6
    _send(w3, admin, env.usdc.functions.mint(alice, amount))
    _send(w3, alice, env.usdc.functions.approve(env.ctf.address, amount))
    _send(
        w3,
        alice,
        env.ctf.functions.splitPosition(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2], amount
        ),
    )

    # Cannot open before startAt
    _warp_to(w3, m.start - 5)
    _expect_revert_tx(w3, alice, env.controller.functions.open(m.market_id), "NotReady")

    # Open at startAt (permissionless)
    _warp_to(w3, m.start)
    _send(w3, alice, env.controller.functions.open(m.market_id))
    opened = _decode_market(env.factory.functions.getMarket(m.market_id).call())
    assert opened.openingPriceE18 == 100 * 10**18
    assert opened.openingObservedAt == m.start
    assert opened.openingRoundId == 0
    assert opened.status == STATUS_OPEN

    # Cannot open twice or settle before closeAt
    _expect_revert_tx(w3, alice, env.controller.functions.open(m.market_id), "NotReady")
    _warp_to(w3, m.close - 5)
    _expect_revert_tx(w3, alice, env.controller.functions.settle(m.market_id), "NotReady")

    # Equal closing price resolves YES (yesPayout == 10_000)
    _warp_to(w3, m.close)
    _send(w3, alice, env.controller.functions.settle(m.market_id))
    resolved = _decode_market(env.factory.functions.getMarket(m.market_id).call())
    assert resolved.closingPriceE18 == 100 * 10**18
    assert resolved.closingObservedAt == m.close
    assert resolved.closingRoundId == 0
    assert resolved.yesPayout == 10_000
    assert resolved.status == STATUS_RESOLVED

    assert env.ctf.functions.payoutDenominator(resolved.conditionId).call() == 10_000
    assert env.ctf.functions.payouts(resolved.conditionId, 0).call() == 10_000
    assert env.ctf.functions.payouts(resolved.conditionId, 1).call() == 0

    # Cannot settle twice
    _expect_revert_tx(w3, alice, env.controller.functions.settle(m.market_id), "NotReady")

    # Winner redeems 100%
    before = env.usdc.functions.balanceOf(alice).call()
    _send(
        w3,
        alice,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, resolved.conditionId, [1, 2]
        ),
    )
    assert env.usdc.functions.balanceOf(alice).call() - before == amount


def test_lower_closing_price_resolves_no_and_no_holder_redeems_100_percent(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    alice = _addr(accounts[1])
    bob = _addr(accounts[2])
    env = _setup_core(w3, admin)
    m = _create_default_market(
        w3,
        env,
        admin,
        "lower-no",
        open_price=100 * 10**18,
        close_price=99 * 10**18,
    )

    amount = 100 * 10**6
    _send(w3, admin, env.usdc.functions.mint(alice, amount))
    _send(w3, alice, env.usdc.functions.approve(env.ctf.address, amount))
    _send(
        w3,
        alice,
        env.ctf.functions.splitPosition(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2], amount
        ),
    )
    # Transfer all NO shares to Bob so Alice holds only YES and Bob holds only NO
    _send(
        w3,
        alice,
        env.ctf.functions.safeTransferFrom(
            alice, bob, m.market.noPositionId, amount, b""
        ),
    )
    assert env.ctf.functions.balanceOf(alice, m.market.yesPositionId).call() == amount
    assert env.ctf.functions.balanceOf(alice, m.market.noPositionId).call() == 0
    assert env.ctf.functions.balanceOf(bob, m.market.noPositionId).call() == amount

    _warp_to(w3, m.start)
    _send(w3, admin, env.controller.functions.open(m.market_id))
    _warp_to(w3, m.close)
    _send(w3, admin, env.controller.functions.settle(m.market_id))

    resolved = _decode_market(env.factory.functions.getMarket(m.market_id).call())
    assert resolved.yesPayout == 0
    assert resolved.status == STATUS_RESOLVED
    assert env.ctf.functions.payoutDenominator(resolved.conditionId).call() == 10_000
    assert env.ctf.functions.payouts(resolved.conditionId, 0).call() == 0
    assert env.ctf.functions.payouts(resolved.conditionId, 1).call() == 10_000

    # YES holder (Alice) receives 0
    alice_before = env.usdc.functions.balanceOf(alice).call()
    _send(
        w3,
        alice,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, resolved.conditionId, [1, 2]
        ),
    )
    assert env.usdc.functions.balanceOf(alice).call() == alice_before

    # NO holder (Bob) redeems 100%
    bob_before = env.usdc.functions.balanceOf(bob).call()
    _send(
        w3,
        bob,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, resolved.conditionId, [1, 2]
        ),
    )
    assert env.usdc.functions.balanceOf(bob).call() - bob_before == amount
    assert env.ctf.functions.balanceOf(bob, m.market.noPositionId).call() == 0


def test_split_and_merge_round_trip_returns_collateral_and_zeroes_balances(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    alice = _addr(accounts[1])
    env = _setup_core(w3, admin)
    m = _create_default_market(w3, env, admin, "split-merge")

    mint_amount = 1_000 * 10**6
    split_amount = 100 * 10**6
    _send(w3, admin, env.usdc.functions.mint(alice, mint_amount))
    _send(w3, alice, env.usdc.functions.approve(env.ctf.address, mint_amount))

    _send(
        w3,
        alice,
        env.ctf.functions.splitPosition(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2], split_amount
        ),
    )
    assert env.ctf.functions.balanceOf(alice, m.market.yesPositionId).call() == split_amount
    assert env.ctf.functions.balanceOf(alice, m.market.noPositionId).call() == split_amount
    assert env.usdc.functions.balanceOf(alice).call() == mint_amount - split_amount

    _send(
        w3,
        alice,
        env.ctf.functions.mergePositions(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2], split_amount
        ),
    )
    assert env.usdc.functions.balanceOf(alice).call() == mint_amount
    assert env.ctf.functions.balanceOf(alice, m.market.yesPositionId).call() == 0
    assert env.ctf.functions.balanceOf(alice, m.market.noPositionId).call() == 0


def test_void_market_invalid_50_50_redemption_and_guards(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    alice = _addr(accounts[1])
    bob = _addr(accounts[2])
    env = _setup_core(w3, admin)
    m = _create_default_market(w3, env, admin, "void-invalid")

    amount = 100 * 10**6
    _send(w3, admin, env.usdc.functions.mint(alice, amount))
    _send(w3, alice, env.usdc.functions.approve(env.ctf.address, amount))
    _send(
        w3,
        alice,
        env.ctf.functions.splitPosition(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2], amount
        ),
    )
    # Alice keeps 100 YES, Bob receives 100 NO
    _send(
        w3,
        alice,
        env.ctf.functions.safeTransferFrom(
            alice, bob, m.market.noPositionId, amount, b""
        ),
    )

    reason = _keccak("missing-boundary-history")

    # Voiding before closeAt reverts
    _warp_to(w3, m.close - 5)
    _expect_revert_tx(
        w3, admin, env.controller.functions.voidMarket(m.market_id, reason), "NotReady"
    )

    _warp_to(w3, m.close)
    # Non-admin reverts
    _expect_revert_tx(
        w3, alice, env.controller.functions.voidMarket(m.market_id, reason), "Unauthorized"
    )
    # Empty reason reverts
    _expect_revert_tx(
        w3,
        admin,
        env.controller.functions.voidMarket(m.market_id, ZERO_BYTES32),
        "NotReady",
    )

    # Admin voids market after closeAt
    _send(w3, admin, env.controller.functions.voidMarket(m.market_id, reason))

    invalid = _decode_market(env.factory.functions.getMarket(m.market_id).call())
    assert invalid.status == STATUS_INVALID
    assert invalid.yesPayout == 5_000
    assert invalid.closingObservedAt == m.close
    assert env.ctf.functions.payoutDenominator(m.market.conditionId).call() == 10_000
    assert env.ctf.functions.payouts(m.market.conditionId, 0).call() == 5_000
    assert env.ctf.functions.payouts(m.market.conditionId, 1).call() == 5_000

    # Both YES holder (Alice) and NO holder (Bob) redeem 50% each
    alice_before = env.usdc.functions.balanceOf(alice).call()
    bob_before = env.usdc.functions.balanceOf(bob).call()
    _send(
        w3,
        alice,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2]
        ),
    )
    _send(
        w3,
        bob,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, m.market.conditionId, [1, 2]
        ),
    )
    assert env.usdc.functions.balanceOf(alice).call() - alice_before == amount // 2
    assert env.usdc.functions.balanceOf(bob).call() - bob_before == amount // 2


def test_recovery_after_whole_round_preserves_scheduled_boundaries(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    env = _setup_core(w3, admin)
    m = _create_default_market(
        w3,
        env,
        admin,
        "delayed-recovery",
        open_price=100 * 10**18,
        close_price=99 * 10**18,
    )

    _warp_to(w3, m.close + 120)
    _send(w3, admin, env.controller.functions.open(m.market_id))
    _send(w3, admin, env.controller.functions.settle(m.market_id))

    recovered = _decode_market(env.factory.functions.getMarket(m.market_id).call())
    assert recovered.openingObservedAt == m.start
    assert recovered.closingObservedAt == m.close
    assert recovered.openingPriceE18 == 100 * 10**18
    assert recovered.closingPriceE18 == 99 * 10**18
    assert recovered.yesPayout == 0
    assert recovered.status == STATUS_RESOLVED


def test_full_chainlink_feed_lifecycle_higher_and_lower(
    w3: Web3, accounts: list[Any]
) -> None:
    admin = _addr(accounts[0])
    publisher = _addr(accounts[1])
    alice = _addr(accounts[2])
    bob = _addr(accounts[3])

    env = _setup_core(w3, admin)
    feed = _deploy(w3, admin, "LocalTwapAggregatorV3", publisher)
    sequencer = _deploy(w3, admin, "MockAggregatorV3", 0, "Base Sequencer Uptime")
    _send(w3, admin, sequencer.functions.setRound(1, 0, 1))
    cl_oracle = _deploy(
        w3, admin, "ChainlinkHistoricalPriceOracle", feed.address, sequencer.address, 3600, 64
    )

    # ---- Market 1: closing price HIGHER than opening -> YES wins ----
    start_up = _now(w3) + 60
    close_up = start_up + 300
    market_up_id = _keccak("btc-5m-chainlink-up")
    _send(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_up_id,
            _b32("BTC"),
            300,
            ORACLE_CHAINLINK_FEED,
            3600,
            start_up,
            close_up,
            cl_oracle.address,
            _keccak("btc-5m-chainlink-up-q"),
        ),
    )
    m_up = _decode_market(env.factory.functions.getMarket(market_up_id).call())

    stake = 100 * 10**6
    _send(w3, admin, env.usdc.functions.mint(alice, stake))
    _send(w3, alice, env.usdc.functions.approve(env.ctf.address, stake))
    _send(
        w3,
        alice,
        env.ctf.functions.splitPosition(
            env.usdc.address, ZERO_BYTES32, m_up.conditionId, [1, 2], stake
        ),
    )
    _send(
        w3,
        alice,
        env.ctf.functions.safeTransferFrom(alice, bob, m_up.noPositionId, stake, b""),
    )

    open_ts_up = start_up - 10
    _warp_to(w3, open_ts_up)
    _send(w3, publisher, feed.functions.publish(95_000 * 10**8, open_ts_up))

    _warp_to(w3, start_up)
    _send(w3, admin, env.controller.functions.open(market_up_id))
    opened_up = _decode_market(env.factory.functions.getMarket(market_up_id).call())
    assert opened_up.oracleType == ORACLE_CHAINLINK_FEED
    assert opened_up.twapWindow == 0
    assert opened_up.oracleConfig == 3600
    assert opened_up.openingPriceE18 == 95_000 * 10**18
    assert opened_up.openingObservedAt == open_ts_up
    assert opened_up.openingRoundId == 1
    assert opened_up.status == STATUS_OPEN

    close_ts_up = close_up - 5
    _warp_to(w3, close_ts_up)
    _send(w3, publisher, feed.functions.publish(96_500 * 10**8, close_ts_up))

    _warp_to(w3, close_up)
    _send(w3, admin, env.controller.functions.settle(market_up_id))
    resolved_up = _decode_market(env.factory.functions.getMarket(market_up_id).call())
    assert resolved_up.closingPriceE18 == 96_500 * 10**18
    assert resolved_up.closingObservedAt == close_ts_up
    assert resolved_up.closingRoundId == 2
    assert resolved_up.yesPayout == 10_000
    assert resolved_up.status == STATUS_RESOLVED

    alice_before = env.usdc.functions.balanceOf(alice).call()
    bob_before = env.usdc.functions.balanceOf(bob).call()
    _send(
        w3,
        alice,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, m_up.conditionId, [1, 2]
        ),
    )
    _send(
        w3,
        bob,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, m_up.conditionId, [1, 2]
        ),
    )
    assert env.usdc.functions.balanceOf(alice).call() - alice_before == stake
    assert env.usdc.functions.balanceOf(bob).call() == bob_before

    # ---- Market 2: closing price LOWER than opening -> NO wins ----
    start_dn = _now(w3) + 60
    close_dn = start_dn + 300
    market_dn_id = _keccak("btc-5m-chainlink-down")
    _send(
        w3,
        admin,
        env.factory.functions.createMarket(
            market_dn_id,
            _b32("BTC"),
            300,
            ORACLE_CHAINLINK_FEED,
            3600,
            start_dn,
            close_dn,
            cl_oracle.address,
            _keccak("btc-5m-chainlink-down-q"),
        ),
    )
    m_dn = _decode_market(env.factory.functions.getMarket(market_dn_id).call())

    _send(w3, admin, env.usdc.functions.mint(alice, stake))
    _send(w3, alice, env.usdc.functions.approve(env.ctf.address, stake))
    _send(
        w3,
        alice,
        env.ctf.functions.splitPosition(
            env.usdc.address, ZERO_BYTES32, m_dn.conditionId, [1, 2], stake
        ),
    )
    _send(
        w3,
        alice,
        env.ctf.functions.safeTransferFrom(alice, bob, m_dn.noPositionId, stake, b""),
    )

    open_ts_dn = start_dn - 10
    _warp_to(w3, open_ts_dn)
    _send(w3, publisher, feed.functions.publish(96_000 * 10**8, open_ts_dn))

    _warp_to(w3, start_dn)
    _send(w3, admin, env.controller.functions.open(market_dn_id))
    opened_dn = _decode_market(env.factory.functions.getMarket(market_dn_id).call())
    assert opened_dn.openingPriceE18 == 96_000 * 10**18
    assert opened_dn.openingObservedAt == open_ts_dn
    assert opened_dn.openingRoundId == 3

    close_ts_dn = close_dn - 5
    _warp_to(w3, close_ts_dn)
    _send(w3, publisher, feed.functions.publish(94_000 * 10**8, close_ts_dn))

    _warp_to(w3, close_dn)
    _send(w3, admin, env.controller.functions.settle(market_dn_id))
    resolved_dn = _decode_market(env.factory.functions.getMarket(market_dn_id).call())
    assert resolved_dn.closingPriceE18 == 94_000 * 10**18
    assert resolved_dn.closingObservedAt == close_ts_dn
    assert resolved_dn.closingRoundId == 4
    assert resolved_dn.yesPayout == 0
    assert resolved_dn.status == STATUS_RESOLVED

    alice_before_dn = env.usdc.functions.balanceOf(alice).call()
    bob_before_dn = env.usdc.functions.balanceOf(bob).call()
    _send(
        w3,
        alice,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, m_dn.conditionId, [1, 2]
        ),
    )
    _send(
        w3,
        bob,
        env.ctf.functions.redeemPositions(
            env.usdc.address, ZERO_BYTES32, m_dn.conditionId, [1, 2]
        ),
    )
    assert env.usdc.functions.balanceOf(alice).call() == alice_before_dn
    assert env.usdc.functions.balanceOf(bob).call() - bob_before_dn == stake
