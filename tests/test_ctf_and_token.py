"""Unit tests for MockERC20.vy and ConditionalTokens.vy."""

from __future__ import annotations

import pytest
from eth_utils import keccak
from web3 import Web3

from conftest import deploy_contract, expect_revert, send_tx

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
ZERO_BYTES32 = b"\x00" * 32
MAX_UINT256 = (1 << 256) - 1


def _packed_condition_id(oracle: str, question_id: bytes, outcome_slots: int) -> bytes:
    return keccak(
        bytes.fromhex(oracle.removeprefix("0x"))
        + question_id
        + outcome_slots.to_bytes(32, "big")
    )


def _packed_collection_id(parent: bytes, condition_id: bytes, index_set: int) -> bytes:
    return keccak(parent + condition_id + index_set.to_bytes(32, "big"))


def _packed_position_id(collateral: str, collection_id: bytes) -> int:
    return int.from_bytes(
        keccak(bytes.fromhex(collateral.removeprefix("0x")) + collection_id),
        "big",
    )


# ---------------------------------------------------------------------------
# MockERC20 tests
# ---------------------------------------------------------------------------


def test_mock_erc20_metadata_and_mint(w3: Web3, accounts: list[str]) -> None:
    alice = accounts[1]
    token = deploy_contract(w3, "MockERC20", "Test USDC", "USDC", 6)

    assert token.functions.name().call() == "Test USDC"
    assert token.functions.symbol().call() == "USDC"
    assert token.functions.decimals().call() == 6
    assert token.functions.totalSupply().call() == 0
    assert token.functions.balanceOf(alice).call() == 0

    receipt = send_tx(w3, token.functions.mint(alice, 1_500_000))
    assert token.functions.balanceOf(alice).call() == 1_500_000
    assert token.functions.totalSupply().call() == 1_500_000

    logs = token.events.Transfer().process_receipt(receipt)
    assert len(logs) == 1
    assert logs[0]["args"]["sender"] == ZERO_ADDRESS
    assert logs[0]["args"]["receiver"] == alice
    assert logs[0]["args"]["value"] == 1_500_000


def test_mock_erc20_transfer_and_insufficient_balance_revert(
    w3: Web3, accounts: list[str]
) -> None:
    alice, bob = accounts[1], accounts[2]
    token = deploy_contract(w3, "MockERC20", "Test USDC", "USDC", 6)
    send_tx(w3, token.functions.mint(alice, 100_000))

    receipt = send_tx(w3, token.functions.transfer(bob, 40_000), sender=alice)
    assert token.functions.balanceOf(alice).call() == 60_000
    assert token.functions.balanceOf(bob).call() == 40_000

    logs = token.events.Transfer().process_receipt(receipt)
    assert len(logs) == 1
    assert logs[0]["args"]["sender"] == alice
    assert logs[0]["args"]["receiver"] == bob
    assert logs[0]["args"]["value"] == 40_000

    with expect_revert("balance"):
        token.functions.transfer(bob, 60_001).transact({"from": alice})


def test_mock_erc20_approve_and_transfer_from_finite_and_unlimited(
    w3: Web3, accounts: list[str]
) -> None:
    alice, bob, carol = accounts[1], accounts[2], accounts[3]
    token = deploy_contract(w3, "MockERC20", "Test USDC", "USDC", 6)
    send_tx(w3, token.functions.mint(alice, 500_000))

    # Finite allowance
    receipt = send_tx(w3, token.functions.approve(bob, 100_000), sender=alice)
    assert token.functions.allowance(alice, bob).call() == 100_000
    approval_logs = token.events.Approval().process_receipt(receipt)
    assert len(approval_logs) == 1
    assert approval_logs[0]["args"]["owner"] == alice
    assert approval_logs[0]["args"]["spender"] == bob
    assert approval_logs[0]["args"]["value"] == 100_000

    send_tx(w3, token.functions.transferFrom(alice, carol, 60_000), sender=bob)
    assert token.functions.balanceOf(alice).call() == 440_000
    assert token.functions.balanceOf(carol).call() == 60_000
    assert token.functions.allowance(alice, bob).call() == 40_000

    # Exceeding remaining allowance reverts
    with expect_revert("allowance"):
        token.functions.transferFrom(alice, carol, 40_001).transact({"from": bob})

    # Unlimited allowance (2**256 - 1) is not decremented
    send_tx(w3, token.functions.approve(bob, MAX_UINT256), sender=alice)
    assert token.functions.allowance(alice, bob).call() == MAX_UINT256

    send_tx(w3, token.functions.transferFrom(alice, carol, 100_000), sender=bob)
    assert token.functions.balanceOf(alice).call() == 340_000
    assert token.functions.balanceOf(carol).call() == 160_000
    assert token.functions.allowance(alice, bob).call() == MAX_UINT256

    # Unlimited allowance still reverts if owner balance is insufficient
    with expect_revert("balance"):
        token.functions.transferFrom(alice, carol, 340_001).transact({"from": bob})


# ---------------------------------------------------------------------------
# ConditionalTokens tests
# ---------------------------------------------------------------------------


@pytest.fixture()
def ctf_env(w3: Web3, accounts: list[str]) -> dict:
    oracle = accounts[0]
    alice = accounts[1]
    bob = accounts[2]
    operator = accounts[3]

    usdc = deploy_contract(w3, "MockERC20", "Test USDC", "USDC", 6)
    ctf = deploy_contract(w3, "ConditionalTokens")
    question_id = keccak(b"mindbet-btc-5m-q1")

    send_tx(w3, usdc.functions.mint(alice, 1_000_000_000))
    send_tx(w3, usdc.functions.mint(bob, 1_000_000_000))
    send_tx(w3, usdc.functions.approve(ctf.address, MAX_UINT256), sender=alice)
    send_tx(w3, usdc.functions.approve(ctf.address, MAX_UINT256), sender=bob)

    return {
        "w3": w3,
        "oracle": oracle,
        "alice": alice,
        "bob": bob,
        "operator": operator,
        "usdc": usdc,
        "ctf": ctf,
        "question_id": question_id,
    }


def test_ctf_prepare_condition_and_id_helpers(ctf_env: dict) -> None:
    w3 = ctf_env["w3"]
    ctf = ctf_env["ctf"]
    usdc = ctf_env["usdc"]
    oracle = ctf_env["oracle"]
    question_id = ctf_env["question_id"]

    expected_cid = _packed_condition_id(oracle, question_id, 2)
    assert ctf.functions.getConditionId(oracle, question_id, 2).call() == expected_cid
    assert ctf.functions.getOutcomeSlotCount(expected_cid).call() == 0

    # Non-binary outcome slot counts must revert
    for bad_slots in (0, 1, 3):
        with expect_revert("only binary"):
            ctf.functions.prepareCondition(oracle, question_id, bad_slots).transact(
                {"from": oracle}
            )

    receipt = send_tx(w3, ctf.functions.prepareCondition(oracle, question_id, 2))
    assert ctf.functions.getOutcomeSlotCount(expected_cid).call() == 2
    assert ctf.functions.conditionOracle(expected_cid).call() == oracle

    logs = ctf.events.ConditionPreparation().process_receipt(receipt)
    assert len(logs) == 1
    assert logs[0]["args"]["conditionId"] == expected_cid
    assert logs[0]["args"]["oracle"] == oracle
    assert logs[0]["args"]["questionId"] == question_id
    assert logs[0]["args"]["outcomeSlotCount"] == 2

    # Duplicate preparation reverts
    with expect_revert("prepared"):
        ctf.functions.prepareCondition(oracle, question_id, 2).transact({"from": oracle})

    # Verify collection & position ID formulas
    yes_col = _packed_collection_id(ZERO_BYTES32, expected_cid, 1)
    no_col = _packed_collection_id(ZERO_BYTES32, expected_cid, 2)
    assert ctf.functions.getCollectionId(ZERO_BYTES32, expected_cid, 1).call() == yes_col
    assert ctf.functions.getCollectionId(ZERO_BYTES32, expected_cid, 2).call() == no_col
    assert (
        ctf.functions.getPositionId(usdc.address, yes_col).call()
        == _packed_position_id(usdc.address, yes_col)
    )
    assert (
        ctf.functions.getPositionId(usdc.address, no_col).call()
        == _packed_position_id(usdc.address, no_col)
    )


def test_ctf_split_and_merge_positions(ctf_env: dict) -> None:
    w3 = ctf_env["w3"]
    ctf = ctf_env["ctf"]
    usdc = ctf_env["usdc"]
    oracle = ctf_env["oracle"]
    alice = ctf_env["alice"]
    question_id = ctf_env["question_id"]

    cid = ctf.functions.getConditionId(oracle, question_id, 2).call()
    yes_id = ctf.functions.getPositionId(
        usdc.address, ctf.functions.getCollectionId(ZERO_BYTES32, cid, 1).call()
    ).call()
    no_id = ctf.functions.getPositionId(
        usdc.address, ctf.functions.getCollectionId(ZERO_BYTES32, cid, 2).call()
    ).call()

    # Unprepared condition reverts
    with expect_revert("condition"):
        ctf.functions.splitPosition(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 100_000_000
        ).transact({"from": alice})

    send_tx(w3, ctf.functions.prepareCondition(oracle, question_id, 2))

    # Non-binary partition reverts
    with expect_revert("binary partition"):
        ctf.functions.splitPosition(
            usdc.address, ZERO_BYTES32, cid, [1, 3], 100_000_000
        ).transact({"from": alice})

    before_usdc = usdc.functions.balanceOf(alice).call()
    split_rcpt = send_tx(
        w3,
        ctf.functions.splitPosition(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 100_000_000
        ),
        sender=alice,
    )
    assert usdc.functions.balanceOf(alice).call() == before_usdc - 100_000_000
    assert usdc.functions.balanceOf(ctf.address).call() == 100_000_000
    assert ctf.functions.balanceOf(alice, yes_id).call() == 100_000_000
    assert ctf.functions.balanceOf(alice, no_id).call() == 100_000_000

    split_logs = ctf.events.PositionSplit().process_receipt(split_rcpt)
    assert len(split_logs) == 1
    assert split_logs[0]["args"]["stakeholder"] == alice
    assert split_logs[0]["args"]["amount"] == 100_000_000

    # Partial merge
    merge_rcpt = send_tx(
        w3,
        ctf.functions.mergePositions(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 40_000_000
        ),
        sender=alice,
    )
    assert usdc.functions.balanceOf(alice).call() == before_usdc - 60_000_000
    assert ctf.functions.balanceOf(alice, yes_id).call() == 60_000_000
    assert ctf.functions.balanceOf(alice, no_id).call() == 60_000_000

    merge_logs = ctf.events.PositionsMerge().process_receipt(merge_rcpt)
    assert len(merge_logs) == 1
    assert merge_logs[0]["args"]["amount"] == 40_000_000

    # Merging more than held reverts
    with expect_revert("positions"):
        ctf.functions.mergePositions(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 60_000_001
        ).transact({"from": alice})


def test_ctf_safe_transfer_from_and_approvals(ctf_env: dict) -> None:
    w3 = ctf_env["w3"]
    ctf = ctf_env["ctf"]
    usdc = ctf_env["usdc"]
    oracle = ctf_env["oracle"]
    alice = ctf_env["alice"]
    bob = ctf_env["bob"]
    operator = ctf_env["operator"]
    question_id = ctf_env["question_id"]

    send_tx(w3, ctf.functions.prepareCondition(oracle, question_id, 2))
    cid = ctf.functions.getConditionId(oracle, question_id, 2).call()
    yes_id = ctf.functions.getPositionId(
        usdc.address, ctf.functions.getCollectionId(ZERO_BYTES32, cid, 1).call()
    ).call()
    send_tx(
        w3,
        ctf.functions.splitPosition(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 50_000_000
        ),
        sender=alice,
    )

    # Owner transfer works
    rcpt = send_tx(
        w3,
        ctf.functions.safeTransferFrom(alice, bob, yes_id, 10_000_000, b""),
        sender=alice,
    )
    assert ctf.functions.balanceOf(alice, yes_id).call() == 40_000_000
    assert ctf.functions.balanceOf(bob, yes_id).call() == 10_000_000
    tf_logs = ctf.events.TransferSingle().process_receipt(rcpt)
    assert len(tf_logs) == 1
    assert tf_logs[0]["args"]["operator"] == alice
    assert tf_logs[0]["args"]["sender"] == alice
    assert tf_logs[0]["args"]["receiver"] == bob
    assert tf_logs[0]["args"]["id"] == yes_id
    assert tf_logs[0]["args"]["value"] == 10_000_000

    # Unapproved operator reverts
    assert ctf.functions.isApprovedForAll(alice, operator).call() is False
    with expect_revert("not approved"):
        ctf.functions.safeTransferFrom(alice, bob, yes_id, 5_000_000, b"").transact(
            {"from": operator}
        )

    # Approved operator succeeds
    app_rcpt = send_tx(
        w3, ctf.functions.setApprovalForAll(operator, True), sender=alice
    )
    assert ctf.functions.isApprovedForAll(alice, operator).call() is True
    app_logs = ctf.events.ApprovalForAll().process_receipt(app_rcpt)
    assert len(app_logs) == 1
    assert app_logs[0]["args"]["owner"] == alice
    assert app_logs[0]["args"]["operator"] == operator
    assert app_logs[0]["args"]["approved"] is True

    send_tx(
        w3,
        ctf.functions.safeTransferFrom(alice, bob, yes_id, 15_000_000, b""),
        sender=operator,
    )
    assert ctf.functions.balanceOf(alice, yes_id).call() == 25_000_000
    assert ctf.functions.balanceOf(bob, yes_id).call() == 25_000_000

    # Zero address and insufficient balance revert
    with expect_revert("zero address"):
        ctf.functions.safeTransferFrom(
            alice, ZERO_ADDRESS, yes_id, 1, b""
        ).transact({"from": alice})
    with expect_revert("position balance"):
        ctf.functions.safeTransferFrom(
            alice, bob, yes_id, 25_000_001, b""
        ).transact({"from": alice})

    # Revoking approval blocks operator again
    send_tx(w3, ctf.functions.setApprovalForAll(operator, False), sender=alice)
    assert ctf.functions.isApprovedForAll(alice, operator).call() is False
    with expect_revert("not approved"):
        ctf.functions.safeTransferFrom(alice, bob, yes_id, 1, b"").transact(
            {"from": operator}
        )


def test_ctf_report_payouts_access_and_double_report_guards(ctf_env: dict) -> None:
    w3 = ctf_env["w3"]
    ctf = ctf_env["ctf"]
    oracle = ctf_env["oracle"]
    alice = ctf_env["alice"]
    question_id = ctf_env["question_id"]

    send_tx(w3, ctf.functions.prepareCondition(oracle, question_id, 2))
    cid = ctf.functions.getConditionId(oracle, question_id, 2).call()

    # Non-oracle cannot report payouts (conditionId derived from msg.sender is unprepared)
    with expect_revert("invalid"):
        ctf.functions.reportPayouts(question_id, [10_000, 0]).transact({"from": alice})

    # Zero payout denominator reverts
    with expect_revert("zero payout"):
        ctf.functions.reportPayouts(question_id, [0, 0]).transact({"from": oracle})

    # Wrong length reverts
    with expect_revert("only binary"):
        ctf.functions.reportPayouts(question_id, [10_000]).transact({"from": oracle})

    # Valid report succeeds
    rcpt = send_tx(
        w3, ctf.functions.reportPayouts(question_id, [10_000, 0]), sender=oracle
    )
    assert ctf.functions.payoutDenominator(cid).call() == 10_000
    assert ctf.functions.payoutNumerators(cid, 0).call() == 10_000
    assert ctf.functions.payoutNumerators(cid, 1).call() == 0
    assert ctf.functions.payouts(cid, 0).call() == 10_000
    assert ctf.functions.payouts(cid, 1).call() == 0

    res_logs = ctf.events.ConditionResolution().process_receipt(rcpt)
    assert len(res_logs) == 1
    assert res_logs[0]["args"]["conditionId"] == cid
    assert res_logs[0]["args"]["oracle"] == oracle
    assert res_logs[0]["args"]["payoutNumerators"] == [10_000, 0]

    # Double report reverts
    with expect_revert("invalid"):
        ctf.functions.reportPayouts(question_id, [0, 10_000]).transact({"from": oracle})


@pytest.mark.parametrize(
    ("payouts", "expected_alice_payout", "expected_bob_payout"),
    [
        # Alice holds 100 YES, Bob holds 100 NO.
        ([10_000, 0], 100_000_000, 0),
        ([0, 10_000], 0, 100_000_000),
        ([5_000, 5_000], 50_000_000, 50_000_000),
    ],
)
def test_ctf_redeem_positions_all_three_outcomes(
    ctf_env: dict,
    payouts: list[int],
    expected_alice_payout: int,
    expected_bob_payout: int,
) -> None:
    w3 = ctf_env["w3"]
    ctf = ctf_env["ctf"]
    usdc = ctf_env["usdc"]
    oracle = ctf_env["oracle"]
    alice = ctf_env["alice"]
    bob = ctf_env["bob"]
    question_id = ctf_env["question_id"]

    send_tx(w3, ctf.functions.prepareCondition(oracle, question_id, 2))
    cid = ctf.functions.getConditionId(oracle, question_id, 2).call()
    yes_id = ctf.functions.getPositionId(
        usdc.address, ctf.functions.getCollectionId(ZERO_BYTES32, cid, 1).call()
    ).call()
    no_id = ctf.functions.getPositionId(
        usdc.address, ctf.functions.getCollectionId(ZERO_BYTES32, cid, 2).call()
    ).call()

    # Alice splits 100 USDC and transfers all 100 NO shares to Bob.
    send_tx(
        w3,
        ctf.functions.splitPosition(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 100_000_000
        ),
        sender=alice,
    )
    send_tx(
        w3,
        ctf.functions.safeTransferFrom(alice, bob, no_id, 100_000_000, b""),
        sender=alice,
    )
    assert ctf.functions.balanceOf(alice, yes_id).call() == 100_000_000
    assert ctf.functions.balanceOf(alice, no_id).call() == 0
    assert ctf.functions.balanceOf(bob, yes_id).call() == 0
    assert ctf.functions.balanceOf(bob, no_id).call() == 100_000_000

    # Redeem before resolution reverts
    with expect_revert("unresolved"):
        ctf.functions.redeemPositions(
            usdc.address, ZERO_BYTES32, cid, [1, 2]
        ).transact({"from": alice})

    send_tx(w3, ctf.functions.reportPayouts(question_id, payouts), sender=oracle)

    alice_before = usdc.functions.balanceOf(alice).call()
    bob_before = usdc.functions.balanceOf(bob).call()

    alice_rcpt = send_tx(
        w3,
        ctf.functions.redeemPositions(usdc.address, ZERO_BYTES32, cid, [1, 2]),
        sender=alice,
    )
    bob_rcpt = send_tx(
        w3,
        ctf.functions.redeemPositions(usdc.address, ZERO_BYTES32, cid, [1, 2]),
        sender=bob,
    )

    assert usdc.functions.balanceOf(alice).call() == alice_before + expected_alice_payout
    assert usdc.functions.balanceOf(bob).call() == bob_before + expected_bob_payout
    assert ctf.functions.balanceOf(alice, yes_id).call() == 0
    assert ctf.functions.balanceOf(bob, no_id).call() == 0
    assert usdc.functions.balanceOf(ctf.address).call() == 0

    alice_logs = ctf.events.PayoutRedemption().process_receipt(alice_rcpt)
    bob_logs = ctf.events.PayoutRedemption().process_receipt(bob_rcpt)
    assert len(alice_logs) == 1
    assert alice_logs[0]["args"]["payout"] == expected_alice_payout
    assert len(bob_logs) == 1
    assert bob_logs[0]["args"]["payout"] == expected_bob_payout


def test_ctf_security_guards_zero_oracle_unprepared_merge_invalid_indexset(ctf_env: dict) -> None:
    w3 = ctf_env["w3"]
    ctf = ctf_env["ctf"]
    usdc = ctf_env["usdc"]
    oracle = ctf_env["oracle"]
    alice = ctf_env["alice"]
    question_id = ctf_env["question_id"]

    # Zero-address oracle must revert
    with expect_revert("invalid oracle"):
        ctf.functions.prepareCondition(
            "0x0000000000000000000000000000000000000000", question_id, 2
        ).transact({"from": alice})

    # Unprepared condition merge (even amount=0) must revert
    cid = ctf.functions.getConditionId(oracle, question_id, 2).call()
    with expect_revert("condition"):
        ctf.functions.mergePositions(
            usdc.address, ZERO_BYTES32, cid, [1, 2], 0
        ).transact({"from": alice})

    # Non-contract collateral must revert
    send_tx(w3, ctf.functions.prepareCondition(oracle, question_id, 2))
    with expect_revert("collateral"):
        ctf.functions.splitPosition(
            alice, ZERO_BYTES32, cid, [1, 2], 1_000_000
        ).transact({"from": alice})

    # Invalid indexSet (0 or > 3) on redeem must revert
    send_tx(w3, ctf.functions.reportPayouts(question_id, [10_000, 0]), sender=oracle)
    with expect_revert("invalid indexSet"):
        ctf.functions.redeemPositions(
            usdc.address, ZERO_BYTES32, cid, [0]
        ).transact({"from": alice})
    with expect_revert("invalid indexSet"):
        ctf.functions.redeemPositions(
            usdc.address, ZERO_BYTES32, cid, [4]
        ).transact({"from": alice})
