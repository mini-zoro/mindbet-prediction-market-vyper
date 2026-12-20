# pragma version ^0.4.0

"""
@notice Registry for immutable binary BTC/ETH time-boxed markets.
@dev CTF remains the position and payout ledger. The oracle source and both
     boundary observations are stored with the market for auditability.
"""

STATUS_NONE: constant(uint8) = 0
STATUS_CREATED: constant(uint8) = 1
STATUS_OPEN: constant(uint8) = 2
STATUS_RESOLVED: constant(uint8) = 3
STATUS_INVALID: constant(uint8) = 4

ORACLE_UNISWAP_V3_TWAP: constant(uint8) = 0
ORACLE_CHAINLINK_FEED: constant(uint8) = 1


struct Market:
    id: bytes32
    asset: bytes32
    duration: uint32
    twapWindow: uint32
    oracleType: uint8
    oracleConfig: uint32
    startAt: uint64
    closeAt: uint64
    cutoffAt: uint64
    oracle: address
    questionId: bytes32
    conditionId: bytes32
    yesPositionId: uint256
    noPositionId: uint256
    openingPriceE18: uint256
    closingPriceE18: uint256
    openingObservedAt: uint64
    openingRoundId: uint80
    closingObservedAt: uint64
    closingRoundId: uint80
    yesPayout: uint16
    status: uint8


struct PriceObservation:
    priceE18: uint256
    observedAt: uint64
    roundId: uint80


interface IConditionalTokens:
    def prepareCondition(
        oracle: address,
        questionId: bytes32,
        outcomeSlotCount: uint256,
    ): nonpayable

    def reportPayouts(
        questionId: bytes32,
        payouts: DynArray[uint256, 2],
    ): nonpayable

    def getConditionId(
        oracle: address,
        questionId: bytes32,
        outcomeSlotCount: uint256,
    ) -> bytes32: pure

    def getCollectionId(
        parentCollectionId: bytes32,
        conditionId: bytes32,
        indexSet: uint256,
    ) -> bytes32: view

    def getPositionId(
        collateralToken: address,
        collectionId: bytes32,
    ) -> uint256: pure


conditionalTokens: public(immutable(address))
controller: public(address)
collateral: public(immutable(address))
admin: public(immutable(address))
_markets: HashMap[bytes32, Market]


event MarketCreated:
    marketId: indexed(bytes32)
    asset: indexed(bytes32)
    duration: uint32
    oracleType: uint8
    oracleConfig: uint32
    startAt: uint64
    closeAt: uint64
    oracle: address
    conditionId: bytes32
    yesPositionId: uint256
    noPositionId: uint256


event MarketOpened:
    marketId: indexed(bytes32)
    openingPriceE18: uint256
    observedAt: uint64
    roundId: uint80


event MarketResolved:
    marketId: indexed(bytes32)
    closingPriceE18: uint256
    observedAt: uint64
    roundId: uint80
    yesPayout: uint16
    invalid: bool


@deploy
def __init__(conditionalTokens_: address, collateral_: address):
    assert conditionalTokens_.is_contract and collateral_ != empty(address), "InvalidMarket"
    conditionalTokens = conditionalTokens_
    collateral = collateral_
    admin = msg.sender


@external
def setController(controller_: address):
    assert (
        msg.sender == admin
        and self.controller == empty(address)
        and controller_ != empty(address)
    ), "Unauthorized"
    self.controller = controller_


@external
def createMarket(
    marketId: bytes32,
    asset: bytes32,
    duration: uint32,
    oracleType: uint8,
    oracleConfig: uint32,
    startAt: uint64,
    closeAt: uint64,
    oracle: address,
    questionId: bytes32,
) -> Market:
    assert (
        msg.sender == admin
        and marketId != empty(bytes32)
        and asset != empty(bytes32)
        and duration != 0
        and oracleConfig != 0
        and oracleType <= ORACLE_CHAINLINK_FEED
        and oracle != empty(address)
        and questionId != empty(bytes32)
        and self._markets[marketId].status == STATUS_NONE
        and startAt != 0
        and closeAt > startAt
    ), "InvalidMarket"
    assert closeAt - startAt == convert(duration, uint64), "InvalidMarket"
    if oracleType == ORACLE_UNISWAP_V3_TWAP:
        assert oracleConfig <= duration, "InvalidMarket"

    extcall IConditionalTokens(conditionalTokens).prepareCondition(self, questionId, 2)
    conditionId: bytes32 = staticcall IConditionalTokens(conditionalTokens).getConditionId(
        self, questionId, 2
    )
    yesCollection: bytes32 = staticcall IConditionalTokens(conditionalTokens).getCollectionId(
        empty(bytes32), conditionId, 1
    )
    noCollection: bytes32 = staticcall IConditionalTokens(conditionalTokens).getCollectionId(
        empty(bytes32), conditionId, 2
    )
    yesPositionId: uint256 = staticcall IConditionalTokens(conditionalTokens).getPositionId(
        collateral, yesCollection
    )
    noPositionId: uint256 = staticcall IConditionalTokens(conditionalTokens).getPositionId(
        collateral, noCollection
    )

    twapWindow: uint32 = oracleConfig if oracleType == ORACLE_UNISWAP_V3_TWAP else 0
    market: Market = Market(
        id=marketId,
        asset=asset,
        duration=duration,
        twapWindow=twapWindow,
        oracleType=oracleType,
        oracleConfig=oracleConfig,
        startAt=startAt,
        closeAt=closeAt,
        cutoffAt=closeAt,
        oracle=oracle,
        questionId=questionId,
        conditionId=conditionId,
        yesPositionId=yesPositionId,
        noPositionId=noPositionId,
        openingPriceE18=0,
        closingPriceE18=0,
        openingObservedAt=0,
        openingRoundId=0,
        closingObservedAt=0,
        closingRoundId=0,
        yesPayout=0,
        status=STATUS_CREATED,
    )
    self._markets[marketId] = market
    log MarketCreated(
        marketId=marketId,
        asset=asset,
        duration=duration,
        oracleType=oracleType,
        oracleConfig=oracleConfig,
        startAt=startAt,
        closeAt=closeAt,
        oracle=oracle,
        conditionId=conditionId,
        yesPositionId=yesPositionId,
        noPositionId=noPositionId,
    )
    return market


@external
def openMarket(marketId: bytes32, observation: PriceObservation):
    assert msg.sender == self.controller, "Unauthorized"
    status: uint8 = self._markets[marketId].status
    assert status != STATUS_NONE, "UnknownMarket"
    startAt: uint64 = self._markets[marketId].startAt
    assert (
        status == STATUS_CREATED
        and observation.priceE18 != 0
        and observation.observedAt != 0
        and observation.observedAt <= startAt
        and block.timestamp >= convert(startAt, uint256)
    ), "InvalidStatus"
    self._markets[marketId].openingPriceE18 = observation.priceE18
    self._markets[marketId].openingObservedAt = observation.observedAt
    self._markets[marketId].openingRoundId = observation.roundId
    self._markets[marketId].status = STATUS_OPEN
    log MarketOpened(
        marketId=marketId,
        openingPriceE18=observation.priceE18,
        observedAt=observation.observedAt,
        roundId=observation.roundId,
    )


@external
def resolveMarket(
    marketId: bytes32,
    observation: PriceObservation,
    yesPayout: uint16,
    invalid: bool,
):
    assert msg.sender == self.controller, "Unauthorized"
    status: uint8 = self._markets[marketId].status
    assert status != STATUS_NONE, "UnknownMarket"
    closeAt: uint64 = self._markets[marketId].closeAt
    if invalid:
        assert (
            (status == STATUS_CREATED or status == STATUS_OPEN)
            and yesPayout == 5_000
        ), "InvalidStatus"
    else:
        assert (
            status == STATUS_OPEN
            and observation.priceE18 != 0
            and (yesPayout == 0 or yesPayout == 10_000 or yesPayout == 5_000)
        ), "InvalidStatus"
    assert (
        block.timestamp >= convert(closeAt, uint256)
        and observation.observedAt != 0
        and observation.observedAt <= closeAt
    ), "InvalidStatus"

    self._markets[marketId].closingPriceE18 = observation.priceE18
    self._markets[marketId].closingObservedAt = observation.observedAt
    self._markets[marketId].closingRoundId = observation.roundId
    self._markets[marketId].yesPayout = yesPayout
    self._markets[marketId].status = STATUS_INVALID if invalid else STATUS_RESOLVED

    questionId: bytes32 = self._markets[marketId].questionId
    yesPayoutU256: uint256 = convert(yesPayout, uint256)
    payouts: DynArray[uint256, 2] = [yesPayoutU256, 10_000 - yesPayoutU256]
    extcall IConditionalTokens(conditionalTokens).reportPayouts(questionId, payouts)

    log MarketResolved(
        marketId=marketId,
        closingPriceE18=observation.priceE18,
        observedAt=observation.observedAt,
        roundId=observation.roundId,
        yesPayout=yesPayout,
        invalid=invalid,
    )


@external
@view
def getMarket(marketId: bytes32) -> Market:
    market: Market = self._markets[marketId]
    assert market.status != STATUS_NONE, "UnknownMarket"
    return market


@external
@pure
def lifecycleVersion() -> uint256:
    return 2


@external
@view
def getTradeConfig(marketId: bytes32) -> (uint8, uint64, uint64, uint256, uint256):
    market: Market = self._markets[marketId]
    assert market.status != STATUS_NONE, "UnknownMarket"
    return (
        market.status,
        market.startAt,
        market.cutoffAt,
        market.yesPositionId,
        market.noPositionId,
    )
