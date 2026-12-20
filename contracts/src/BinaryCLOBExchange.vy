# pragma version ^0.4.0

"""
@notice Minimal non-custodial CTF settlement endpoint for a Go matcher.
@dev The matcher owns price-time priority off-chain. This contract verifies
     both EIP-712 orders, enforces price crossing and prevents overfills.
"""

MIN_ORDER_NOTIONAL: public(constant(uint256)) = 10_000
TAKER_FEE_BPS: public(constant(uint256)) = 200
_SHARE_SCALE: constant(uint256) = 1_000_000
_FEE_DENOMINATOR: constant(uint256) = 10_000
# 0x7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0
_SECP256K1_HALF_ORDER: constant(uint256) = (
    57896044618658097711785492504343953926418782139537452191302581570759080747168
)
_EIP712_DOMAIN_TYPEHASH: constant(bytes32) = keccak256(
    "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
)
_ORDER_TYPEHASH: constant(bytes32) = keccak256(
    "Order(address maker,bytes32 marketId,uint256 tokenId,bool isBuy,uint256 makerAmount,uint256 takerAmount,uint256 salt,uint256 expiry)"
)


struct Order:
    maker: address
    marketId: bytes32
    tokenId: uint256
    isBuy: bool
    makerAmount: uint256
    takerAmount: uint256
    salt: uint256
    expiry: uint256


interface IERC20Minimal:
    def transferFrom(sender: address, receiver: address, amount: uint256) -> bool: nonpayable


interface IConditionalTokens:
    def safeTransferFrom(
        sender: address,
        receiver: address,
        tokenId: uint256,
        amount: uint256,
        data: Bytes[1],
    ): nonpayable


interface IMarketRegistry:
    def getTradeConfig(marketId: bytes32) -> (uint8, uint64, uint64, uint256, uint256): view


collateral: public(immutable(address))
conditionalTokens: public(immutable(address))
marketRegistry: public(immutable(address))
domainSeparator: public(immutable(bytes32))
feeCollector: public(immutable(address))

filled: public(HashMap[bytes32, uint256])
cancelled: public(HashMap[bytes32, bool])


event OrderCancelled:
    orderHash: indexed(bytes32)
    maker: indexed(address)


event OrdersMatched:
    buyHash: indexed(bytes32)
    sellHash: indexed(bytes32)
    marketId: indexed(bytes32)
    tokenId: uint256
    tokenAmount: uint256
    collateralAmount: uint256
    buyer: address
    seller: address


event FeeCharged:
    buyHash: indexed(bytes32)
    sellHash: indexed(bytes32)
    marketId: indexed(bytes32)
    taker: address
    takerIsBuy: bool
    feeAmount: uint256
    feeTokenId: uint256
    feeCollector: address


@deploy
def __init__(
    collateral_: address,
    conditionalTokens_: address,
    marketRegistry_: address,
):
    assert (
        collateral_.is_contract
        and conditionalTokens_.is_contract
        and marketRegistry_.is_contract
    ), "InvalidOrder"
    collateral = collateral_
    conditionalTokens = conditionalTokens_
    marketRegistry = marketRegistry_
    feeCollector = msg.sender
    domainSeparator = keccak256(
        abi_encode(
            _EIP712_DOMAIN_TYPEHASH,
            keccak256("MindBet Binary CLOB"),
            keccak256("1"),
            chain.id,
            self,
        )
    )


@internal
@view
def _hashOrder(order: Order) -> bytes32:
    structHash: bytes32 = keccak256(
        abi_encode(
            _ORDER_TYPEHASH,
            order.maker,
            order.marketId,
            order.tokenId,
            order.isBuy,
            order.makerAmount,
            order.takerAmount,
            order.salt,
            order.expiry,
        )
    )
    return keccak256(concat(b"\x19\x01", domainSeparator, structHash))


@external
@view
def hashOrder(order: Order) -> bytes32:
    return self._hashOrder(order)


@external
def cancelOrder(order: Order):
    assert msg.sender == order.maker, "InvalidOrder"
    orderHash: bytes32 = self._hashOrder(order)
    self.cancelled[orderHash] = True
    log OrderCancelled(orderHash=orderHash, maker=msg.sender)


@external
@nonreentrant
def matchOrders(
    buy: Order,
    buySignature: Bytes[256],
    sell: Order,
    sellSignature: Bytes[256],
    tokenAmount: uint256,
    takerIsBuy: bool,
) -> uint256:
    assert sell.makerAmount != 0, "InvalidOrder"
    collateralAmount: uint256 = tokenAmount * sell.takerAmount // sell.makerAmount
    self._matchOrders(
        buy,
        buySignature,
        sell,
        sellSignature,
        tokenAmount,
        collateralAmount,
        takerIsBuy,
    )
    return collateralAmount


@external
@nonreentrant
def matchOrdersAtPrice(
    buy: Order,
    buySignature: Bytes[256],
    sell: Order,
    sellSignature: Bytes[256],
    tokenAmount: uint256,
    collateralAmount: uint256,
    takerIsBuy: bool,
) -> uint256:
    self._matchOrders(
        buy,
        buySignature,
        sell,
        sellSignature,
        tokenAmount,
        collateralAmount,
        takerIsBuy,
    )
    return collateralAmount


@internal
@pure
def _quoteTakerFee(
    tokenAmount: uint256,
    collateralAmount: uint256,
    takerIsBuy: bool,
) -> (uint256, uint256):
    if tokenAmount == 0 or collateralAmount == 0 or collateralAmount > tokenAmount:
        return (0, 0)
    cheaperSide: uint256 = collateralAmount
    complement: uint256 = tokenAmount - collateralAmount
    if complement < cheaperSide:
        cheaperSide = complement
    feeAmount: uint256 = TAKER_FEE_BPS * cheaperSide // _FEE_DENOMINATOR
    feeTokenAmount: uint256 = 0
    if takerIsBuy and feeAmount > 0:
        feeTokenAmount = feeAmount * tokenAmount // collateralAmount
    return (feeAmount, feeTokenAmount)


@external
@pure
def quoteTakerFee(
    tokenAmount: uint256,
    collateralAmount: uint256,
    takerIsBuy: bool,
) -> (uint256, uint256):
    return self._quoteTakerFee(tokenAmount, collateralAmount, takerIsBuy)


@external
@pure
def settlementVersion() -> uint256:
    return 3


@internal
def _matchOrders(
    buy: Order,
    buySignature: Bytes[256],
    sell: Order,
    sellSignature: Bytes[256],
    tokenAmount: uint256,
    collateralAmount: uint256,
    takerIsBuy: bool,
):
    assert (
        buy.isBuy
        and not sell.isBuy
        and buy.maker != empty(address)
        and sell.maker != empty(address)
        and buy.marketId == sell.marketId
        and buy.tokenId == sell.tokenId
        and buy.makerAmount >= MIN_ORDER_NOTIONAL
        and buy.takerAmount != 0
        and sell.makerAmount != 0
        and sell.takerAmount >= MIN_ORDER_NOTIONAL
        and tokenAmount != 0
    ), "InvalidOrder"

    status: uint8 = 0
    startAt: uint64 = 0
    cutoffAt: uint64 = 0
    yesPositionId: uint256 = 0
    noPositionId: uint256 = 0
    status, startAt, cutoffAt, yesPositionId, noPositionId = staticcall IMarketRegistry(
        marketRegistry
    ).getTradeConfig(buy.marketId)

    opened: bool = status == 2
    preOpen: bool = status == 1 and block.timestamp < convert(startAt, uint256)
    assert (
        (opened or preOpen)
        and block.timestamp < convert(cutoffAt, uint256)
        and (buy.tokenId == yesPositionId or buy.tokenId == noPositionId)
    ), "InvalidOrder"

    buyHash: bytes32 = self._hashOrder(buy)
    sellHash: bytes32 = self._hashOrder(sell)
    self._validate(buy, buyHash, buySignature, tokenAmount)
    self._validate(sell, sellHash, sellSignature, tokenAmount)

    assert collateralAmount != 0 and collateralAmount <= tokenAmount, "InvalidOrder"
    if takerIsBuy:
        assert buy.isBuy, "InvalidTaker"
    else:
        assert not sell.isBuy, "InvalidTaker"

    # Buyer price is collateral per outcome. Cross multiplication avoids division.
    assert (
        buy.makerAmount * sell.makerAmount >= buy.takerAmount * sell.takerAmount
    ), "PriceNotCrossed"
    assert (
        collateralAmount * sell.makerAmount >= tokenAmount * sell.takerAmount
        and collateralAmount * buy.takerAmount <= tokenAmount * buy.makerAmount
    ), "PriceNotCrossed"

    self.filled[buyHash] += tokenAmount
    self.filled[sellHash] += tokenAmount

    feeAmount: uint256 = 0
    feeTokenAmount: uint256 = 0
    feeAmount, feeTokenAmount = self._quoteTakerFee(
        tokenAmount, collateralAmount, takerIsBuy
    )

    if takerIsBuy:
        assert extcall IERC20Minimal(collateral).transferFrom(
            buy.maker, sell.maker, collateralAmount
        ), "TransferFailed"
        buyerTokenAmount: uint256 = tokenAmount - feeTokenAmount
        if buyerTokenAmount > 0:
            extcall IConditionalTokens(conditionalTokens).safeTransferFrom(
                sell.maker, buy.maker, sell.tokenId, buyerTokenAmount, b""
            )
        if feeTokenAmount > 0:
            extcall IConditionalTokens(conditionalTokens).safeTransferFrom(
                sell.maker, feeCollector, sell.tokenId, feeTokenAmount, b""
            )
    else:
        sellerAmount: uint256 = collateralAmount - feeAmount
        if sellerAmount > 0:
            assert extcall IERC20Minimal(collateral).transferFrom(
                buy.maker, sell.maker, sellerAmount
            ), "TransferFailed"
        if feeAmount > 0:
            assert extcall IERC20Minimal(collateral).transferFrom(
                buy.maker, feeCollector, feeAmount
            ), "TransferFailed"
        extcall IConditionalTokens(conditionalTokens).safeTransferFrom(
            sell.maker, buy.maker, sell.tokenId, tokenAmount, b""
        )

    log OrdersMatched(
        buyHash=buyHash,
        sellHash=sellHash,
        marketId=buy.marketId,
        tokenId=buy.tokenId,
        tokenAmount=tokenAmount,
        collateralAmount=collateralAmount,
        buyer=buy.maker,
        seller=sell.maker,
    )
    if feeAmount > 0:
        log FeeCharged(
            buyHash=buyHash,
            sellHash=sellHash,
            marketId=buy.marketId,
            taker=buy.maker if takerIsBuy else sell.maker,
            takerIsBuy=takerIsBuy,
            feeAmount=feeTokenAmount if takerIsBuy else feeAmount,
            feeTokenId=sell.tokenId if takerIsBuy else 0,
            feeCollector=feeCollector,
        )


@internal
@view
def _validate(
    order: Order,
    orderHash: bytes32,
    signature: Bytes[256],
    tokenAmount: uint256,
):
    tokenCapacity: uint256 = order.takerAmount if order.isBuy else order.makerAmount
    alreadyFilled: uint256 = self.filled[orderHash]
    assert block.timestamp < order.expiry, "Expired"
    assert not self.cancelled[orderHash], "Overfill"
    assert (
        alreadyFilled <= tokenCapacity
        and tokenAmount <= tokenCapacity - alreadyFilled
    ), "Overfill"
    assert len(signature) == 65, "InvalidSignature"
    r: uint256 = convert(slice(signature, 0, 32), uint256)
    s: uint256 = convert(slice(signature, 32, 32), uint256)
    v: uint8 = convert(slice(signature, 64, 1), uint8)
    assert v == 27 or v == 28, "InvalidSignature"
    assert s > 0 and s <= _SECP256K1_HALF_ORDER, "InvalidSignature"
    signer: address = ecrecover(orderHash, v, r, s)
    assert signer != empty(address) and signer == order.maker, "InvalidSignature"
