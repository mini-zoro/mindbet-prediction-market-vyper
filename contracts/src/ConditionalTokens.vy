# pragma version ^0.4.0

interface IERC20:
    def transfer(to: address, amount: uint256) -> bool: nonpayable
    def transferFrom(from_addr: address, to: address, amount: uint256) -> bool: nonpayable

event ConditionPreparation:
    conditionId: indexed(bytes32)
    oracle: indexed(address)
    questionId: indexed(bytes32)
    outcomeSlotCount: uint256

event ConditionResolution:
    conditionId: indexed(bytes32)
    oracle: indexed(address)
    questionId: indexed(bytes32)
    outcomeSlotCount: uint256
    payoutNumerators: DynArray[uint256, 2]

event PositionSplit:
    stakeholder: indexed(address)
    collateralToken: address
    parentCollectionId: indexed(bytes32)
    conditionId: indexed(bytes32)
    partition: DynArray[uint256, 4]
    amount: uint256

event PositionsMerge:
    stakeholder: indexed(address)
    collateralToken: address
    parentCollectionId: indexed(bytes32)
    conditionId: indexed(bytes32)
    partition: DynArray[uint256, 4]
    amount: uint256

event PayoutRedemption:
    redeemer: indexed(address)
    collateralToken: indexed(address)
    parentCollectionId: indexed(bytes32)
    conditionId: bytes32
    indexSets: DynArray[uint256, 4]
    payout: uint256

event ApprovalForAll:
    owner: indexed(address)
    operator: indexed(address)
    approved: bool

event TransferSingle:
    operator: indexed(address)
    sender: indexed(address)
    receiver: indexed(address)
    id: uint256
    value: uint256

_prepared: HashMap[bytes32, bool]
_payouts: HashMap[bytes32, uint256[2]]
payoutDenominator: public(HashMap[bytes32, uint256])
conditionOracle: public(HashMap[bytes32, address])
_balances: HashMap[uint256, HashMap[address, uint256]]
approvals: public(HashMap[address, HashMap[address, bool]])


@external
def prepareCondition(oracle: address, questionId: bytes32, outcomeSlotCount: uint256):
    assert oracle != empty(address), "invalid oracle"
    assert outcomeSlotCount == 2, "only binary"
    conditionId: bytes32 = self._getConditionId(oracle, questionId, outcomeSlotCount)
    assert not self._prepared[conditionId], "prepared"
    self._prepared[conditionId] = True
    self.conditionOracle[conditionId] = oracle
    log ConditionPreparation(
        conditionId=conditionId,
        oracle=oracle,
        questionId=questionId,
        outcomeSlotCount=outcomeSlotCount,
    )


@external
def reportPayouts(questionId: bytes32, payouts_: DynArray[uint256, 2]):
    assert len(payouts_) == 2, "only binary"
    conditionId: bytes32 = self._getConditionId(msg.sender, questionId, 2)
    assert self._prepared[conditionId] and self.payoutDenominator[conditionId] == 0, "invalid"
    denominator: uint256 = payouts_[0] + payouts_[1]
    assert denominator > 0, "zero payout"
    self._payouts[conditionId][0] = payouts_[0]
    self._payouts[conditionId][1] = payouts_[1]
    self.payoutDenominator[conditionId] = denominator
    log ConditionResolution(
        conditionId=conditionId,
        oracle=msg.sender,
        questionId=questionId,
        outcomeSlotCount=2,
        payoutNumerators=payouts_,
    )


@external
@nonreentrant
def splitPosition(
    collateralToken: address,
    parentCollectionId: bytes32,
    conditionId: bytes32,
    partition: DynArray[uint256, 4],
    amount: uint256,
):
    assert collateralToken.is_contract, "collateral"
    assert len(partition) == 2 and partition[0] == 1 and partition[1] == 2, "binary partition"
    assert self._prepared[conditionId], "condition"
    yes: uint256 = self._getPositionId(
        collateralToken, self._getCollectionId(parentCollectionId, conditionId, 1)
    )
    no: uint256 = self._getPositionId(
        collateralToken, self._getCollectionId(parentCollectionId, conditionId, 2)
    )
    self._balances[yes][msg.sender] += amount
    self._balances[no][msg.sender] += amount
    assert extcall IERC20(collateralToken).transferFrom(msg.sender, self, amount), "collateral"
    log PositionSplit(
        stakeholder=msg.sender,
        collateralToken=collateralToken,
        parentCollectionId=parentCollectionId,
        conditionId=conditionId,
        partition=partition,
        amount=amount,
    )


@external
@nonreentrant
def mergePositions(
    collateralToken: address,
    parentCollectionId: bytes32,
    conditionId: bytes32,
    partition: DynArray[uint256, 4],
    amount: uint256,
):
    assert collateralToken.is_contract, "collateral"
    assert len(partition) == 2 and partition[0] == 1 and partition[1] == 2, "binary partition"
    assert self._prepared[conditionId], "condition"
    yes: uint256 = self._getPositionId(
        collateralToken, self._getCollectionId(parentCollectionId, conditionId, 1)
    )
    no: uint256 = self._getPositionId(
        collateralToken, self._getCollectionId(parentCollectionId, conditionId, 2)
    )
    assert (
        self._balances[yes][msg.sender] >= amount and self._balances[no][msg.sender] >= amount
    ), "positions"
    self._balances[yes][msg.sender] -= amount
    self._balances[no][msg.sender] -= amount
    assert extcall IERC20(collateralToken).transfer(msg.sender, amount), "collateral"
    log PositionsMerge(
        stakeholder=msg.sender,
        collateralToken=collateralToken,
        parentCollectionId=parentCollectionId,
        conditionId=conditionId,
        partition=partition,
        amount=amount,
    )


@external
@nonreentrant
def redeemPositions(
    collateralToken: address,
    parentCollectionId: bytes32,
    conditionId: bytes32,
    indexSets: DynArray[uint256, 4],
):
    assert collateralToken.is_contract, "collateral"
    denominator: uint256 = self.payoutDenominator[conditionId]
    assert denominator > 0, "unresolved"
    payout: uint256 = 0
    for indexSet: uint256 in indexSets:
        assert indexSet > 0 and indexSet <= 3, "invalid indexSet"
        positionId: uint256 = self._getPositionId(
            collateralToken, self._getCollectionId(parentCollectionId, conditionId, indexSet)
        )
        amount: uint256 = self._balances[positionId][msg.sender]
        if amount == 0:
            continue
        numerator: uint256 = 0
        if (indexSet & 1) != 0:
            numerator += self._payouts[conditionId][0]
        if (indexSet & 2) != 0:
            numerator += self._payouts[conditionId][1]
        self._balances[positionId][msg.sender] = 0
        payout += (amount * numerator) // denominator
    if payout > 0:
        assert extcall IERC20(collateralToken).transfer(msg.sender, payout), "collateral"
    log PayoutRedemption(
        redeemer=msg.sender,
        collateralToken=collateralToken,
        parentCollectionId=parentCollectionId,
        conditionId=conditionId,
        indexSets=indexSets,
        payout=payout,
    )


@external
@pure
def getConditionId(oracle: address, questionId: bytes32, outcomeSlotCount: uint256) -> bytes32:
    return self._getConditionId(oracle, questionId, outcomeSlotCount)


@external
@pure
def getCollectionId(
    parentCollectionId: bytes32, conditionId: bytes32, indexSet: uint256
) -> bytes32:
    return self._getCollectionId(parentCollectionId, conditionId, indexSet)


@external
@pure
def getPositionId(collateralToken: address, collectionId: bytes32) -> uint256:
    return self._getPositionId(collateralToken, collectionId)


@external
@view
def getOutcomeSlotCount(conditionId: bytes32) -> uint256:
    if self._prepared[conditionId]:
        return 2
    return 0


@external
@view
def payoutNumerators(conditionId: bytes32, index: uint256) -> uint256:
    assert self._prepared[conditionId] and index < 2, "invalid"
    return self._payouts[conditionId][index]


@external
@view
def payouts(conditionId: bytes32, index: uint256) -> uint256:
    assert self._prepared[conditionId] and index < 2, "invalid"
    return self._payouts[conditionId][index]


@external
@view
def balanceOf(owner: address, id: uint256) -> uint256:
    return self._balances[id][owner]


@external
@view
def isApprovedForAll(owner: address, operator: address) -> bool:
    return self.approvals[owner][operator]


@external
def setApprovalForAll(operator: address, approved: bool):
    self.approvals[msg.sender][operator] = approved
    log ApprovalForAll(owner=msg.sender, operator=operator, approved=approved)


@external
def safeTransferFrom(
    from_addr: address,
    to: address,
    id: uint256,
    amount: uint256,
    data: Bytes[256],
):
    assert to != empty(address), "zero address"
    assert msg.sender == from_addr or self.approvals[from_addr][msg.sender], "not approved"
    assert self._balances[id][from_addr] >= amount, "position balance"
    self._balances[id][from_addr] -= amount
    self._balances[id][to] += amount
    log TransferSingle(operator=msg.sender, sender=from_addr, receiver=to, id=id, value=amount)


@internal
@pure
def _getConditionId(oracle: address, questionId: bytes32, outcomeSlotCount: uint256) -> bytes32:
    return keccak256(
        concat(convert(oracle, bytes20), questionId, convert(outcomeSlotCount, bytes32))
    )


@internal
@pure
def _getCollectionId(
    parentCollectionId: bytes32, conditionId: bytes32, indexSet: uint256
) -> bytes32:
    return keccak256(concat(parentCollectionId, conditionId, convert(indexSet, bytes32)))


@internal
@pure
def _getPositionId(collateralToken: address, collectionId: bytes32) -> uint256:
    return convert(keccak256(concat(convert(collateralToken, bytes20), collectionId)), uint256)
