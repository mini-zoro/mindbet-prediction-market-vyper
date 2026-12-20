# pragma version ^0.4.0

"""
@notice Permissionless lifecycle keeper and CTF resolver.
@dev Equal prices resolve to YES, matching the chosen simple short-cycle rule.
"""

STATUS_CREATED: constant(uint8) = 1
STATUS_OPEN: constant(uint8) = 2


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


interface IHistoricalPriceOracle:
    def readPrice(boundary: uint64, sourceConfig: uint32) -> PriceObservation: view


interface IMarketFactory:
    def admin() -> address: view
    def getMarket(marketId: bytes32) -> Market: view
    def openMarket(marketId: bytes32, observation: PriceObservation): nonpayable
    def resolveMarket(
        marketId: bytes32,
        observation: PriceObservation,
        yesPayout: uint16,
        invalid: bool,
    ): nonpayable


conditionalTokens: public(immutable(address))
factory: public(immutable(address))


event BoundaryRecorded:
    marketId: indexed(bytes32)
    opening: bool
    boundary: uint64
    executedAt: uint256


event MarketVoided:
    marketId: indexed(bytes32)
    reason: indexed(bytes32)
    executedAt: uint256


event MarketOpened:
    marketId: indexed(bytes32)
    openingPriceE18: uint256
    observedAt: uint64
    roundId: uint80


event MarketSettled:
    marketId: indexed(bytes32)
    closingPriceE18: uint256
    observedAt: uint64
    roundId: uint80
    yesPayout: uint16


@deploy
def __init__(conditionalTokens_: address, factory_: address):
    assert conditionalTokens_.is_contract and factory_.is_contract, "InvalidMarket"
    conditionalTokens = conditionalTokens_
    factory = factory_


@external
def open(marketId: bytes32):
    market: Market = staticcall IMarketFactory(factory).getMarket(marketId)
    assert (
        block.timestamp >= convert(market.startAt, uint256)
        and market.status == STATUS_CREATED
    ), "NotReady"
    opening: PriceObservation = staticcall IHistoricalPriceOracle(market.oracle).readPrice(
        market.startAt, market.oracleConfig
    )
    assert opening.priceE18 != 0, "InvalidMarket"
    extcall IMarketFactory(factory).openMarket(marketId, opening)
    log MarketOpened(
        marketId=marketId,
        openingPriceE18=opening.priceE18,
        observedAt=opening.observedAt,
        roundId=opening.roundId,
    )
    log BoundaryRecorded(
        marketId=marketId,
        opening=True,
        boundary=market.startAt,
        executedAt=block.timestamp,
    )


@external
def settle(marketId: bytes32):
    market: Market = staticcall IMarketFactory(factory).getMarket(marketId)
    assert (
        block.timestamp >= convert(market.closeAt, uint256)
        and market.status == STATUS_OPEN
    ), "NotReady"
    closing: PriceObservation = staticcall IHistoricalPriceOracle(market.oracle).readPrice(
        market.closeAt, market.oracleConfig
    )
    assert closing.priceE18 != 0, "InvalidMarket"
    yesPayout: uint16 = 10_000 if closing.priceE18 >= market.openingPriceE18 else 0
    extcall IMarketFactory(factory).resolveMarket(marketId, closing, yesPayout, False)
    log MarketSettled(
        marketId=marketId,
        closingPriceE18=closing.priceE18,
        observedAt=closing.observedAt,
        roundId=closing.roundId,
        yesPayout=yesPayout,
    )
    log BoundaryRecorded(
        marketId=marketId,
        opening=False,
        boundary=market.closeAt,
        executedAt=block.timestamp,
    )


@external
def voidMarket(marketId: bytes32, reason: bytes32):
    assert msg.sender == staticcall IMarketFactory(factory).admin(), "Unauthorized"
    market: Market = staticcall IMarketFactory(factory).getMarket(marketId)
    assert (
        reason != empty(bytes32)
        and block.timestamp >= convert(market.closeAt, uint256)
    ), "NotReady"
    extcall IMarketFactory(factory).resolveMarket(
        marketId,
        PriceObservation(priceE18=0, observedAt=market.closeAt, roundId=0),
        5_000,
        True,
    )
    log MarketVoided(marketId=marketId, reason=reason, executedAt=block.timestamp)
