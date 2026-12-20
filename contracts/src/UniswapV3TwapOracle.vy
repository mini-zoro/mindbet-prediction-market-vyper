# pragma version ^0.4.0

"""
@notice Historical geometric TWAP from a fixed Uniswap V3 pool.
@dev Returns quote units per base unit with 18 decimals. Pool direction and
     decimals are explicit so BTC/USDC and ETH/USDC use the same interface.
"""


interface IUniswapV3PoolLike:
    def observe(
        secondsAgos: DynArray[uint32, 2]
    ) -> (DynArray[int56, 4], DynArray[uint160, 4]): view


struct PriceObservation:
    priceE18: uint256
    observedAt: uint64
    roundId: uint80


MIN_TICK: constant(int24) = -887272
MAX_TICK: constant(int24) = 887272

INT56_MIN_I256: constant(int256) = -(1 << 55)
INT56_MAX_I256: constant(int256) = (1 << 55) - 1
INT56_MOD_I256: constant(int256) = 1 << 56

Q64: constant(uint256) = 1 << 64
Q128: constant(uint256) = 1 << 128
Q192: constant(uint256) = 1 << 192

pool: public(immutable(address))
baseIsToken0: public(immutable(bool))
normalizedBaseAmount: public(immutable(uint256))
minWindow: public(immutable(uint32))
maxWindow: public(immutable(uint32))


@deploy
def __init__(
    pool_: address,
    baseIsToken0_: bool,
    baseDecimals: uint8,
    quoteDecimals: uint8,
    minWindow_: uint32,
    maxWindow_: uint32,
):
    assert (
        pool_.is_contract
        and baseDecimals <= 18
        and quoteDecimals <= 18
        and minWindow_ > 0
        and maxWindow_ >= minWindow_
    ), "InvalidConfiguration"
    pool = pool_
    baseIsToken0 = baseIsToken0_
    normalizedBaseAmount = 10 ** (
        convert(baseDecimals, uint256) + 18 - convert(quoteDecimals, uint256)
    )
    minWindow = minWindow_
    maxWindow = maxWindow_


@external
@view
def readPrice(boundary: uint64, window: uint32) -> PriceObservation:
    boundary_u256: uint256 = convert(boundary, uint256)
    window_u256: uint256 = convert(window, uint256)
    assert (
        window >= minWindow
        and window <= maxWindow
        and boundary >= convert(window, uint64)
        and boundary_u256 <= block.timestamp
    ), "InvalidWindow"
    elapsed: uint256 = block.timestamp - boundary_u256
    assert elapsed <= convert(max_value(uint32), uint256) - window_u256, "InvalidWindow"
    end_ago: uint32 = convert(elapsed, uint32)
    start_ago: uint32 = end_ago + window

    seconds_agos: DynArray[uint32, 2] = [start_ago, end_ago]
    ticks: DynArray[int56, 4] = []
    liquidities: DynArray[uint160, 4] = []
    ticks, liquidities = staticcall IUniswapV3PoolLike(pool).observe(seconds_agos)
    assert len(ticks) == 2 and len(liquidities) == 2, "InvalidObservation"

    # Exact 56-bit two's-complement wrapping subtraction: unchecked { delta = ticks[1] - ticks[0]; }
    delta: int256 = convert(ticks[1], int256) - convert(ticks[0], int256)
    if delta > INT56_MAX_I256:
        delta -= INT56_MOD_I256
    elif delta < INT56_MIN_I256:
        delta += INT56_MOD_I256

    window_i256: int256 = convert(window, int256)
    mean: int256 = delta // window_i256
    if delta < 0 and delta % window_i256 != 0:
        mean -= 1
    assert (
        mean >= convert(MIN_TICK, int256) and mean <= convert(MAX_TICK, int256)
    ), "InvalidObservation"

    sqrt_ratio: uint160 = self._get_sqrt_ratio_at_tick(convert(mean, int24))
    sqrt_ratio_u256: uint256 = convert(sqrt_ratio, uint256)
    if sqrt_ratio_u256 <= convert(max_value(uint128), uint256):
        ratio_x192: uint256 = sqrt_ratio_u256 * sqrt_ratio_u256
        price_e18: uint256 = 0
        if baseIsToken0:
            price_e18 = self._mul_div(ratio_x192, normalizedBaseAmount, Q192)
        else:
            price_e18 = self._mul_div(Q192, normalizedBaseAmount, ratio_x192)
        return PriceObservation(priceE18=price_e18, observedAt=boundary, roundId=0)
    else:
        ratio_x128: uint256 = self._mul_div(sqrt_ratio_u256, sqrt_ratio_u256, Q64)
        high_precision_price_e18: uint256 = 0
        if baseIsToken0:
            high_precision_price_e18 = self._mul_div(ratio_x128, normalizedBaseAmount, Q128)
        else:
            high_precision_price_e18 = self._mul_div(Q128, normalizedBaseAmount, ratio_x128)
        return PriceObservation(priceE18=high_precision_price_e18, observedAt=boundary, roundId=0)


@internal
@pure
def _get_sqrt_ratio_at_tick(tick: int24) -> uint160:
    tick_i256: int256 = convert(tick, int256)
    abs_tick: uint256 = convert(-tick_i256, uint256) if tick_i256 < 0 else convert(tick_i256, uint256)
    assert abs_tick <= convert(MAX_TICK, uint256), "T"

    ratio: uint256 = (
        340265354078544963557816517032075149313  # 0xfffcb933bd6fad37aa2d162d1a594001
        if (abs_tick & 1) != 0
        else 340282366920938463463374607431768211456  # 0x100000000000000000000000000000000
    )
    if (abs_tick & 2) != 0:
        ratio = (ratio * 340248342086729790484326174814286782778) >> 128  # 0xfff97272373d413259a46990580e213a
    if (abs_tick & 4) != 0:
        ratio = (ratio * 340214320654664324051920982716015181260) >> 128  # 0xfff2e50f5f656932ef12357cf3c7fdcc
    if (abs_tick & 8) != 0:
        ratio = (ratio * 340146287995602323631171512101879684304) >> 128  # 0xffe5caca7e10e4e61c3624eaa0941cd0
    if (abs_tick & 16) != 0:
        ratio = (ratio * 340010263488231146823593991679159461444) >> 128  # 0xffcb9843d60f6159c9db58835c926644
    if (abs_tick & 32) != 0:
        ratio = (ratio * 339738377640345403697157401104375502016) >> 128  # 0xff973b41fa98c081472e6896dfb254c0
    if (abs_tick & 64) != 0:
        ratio = (ratio * 339195258003219555707034227454543997025) >> 128  # 0xff2ea16466c96a3843ec78b326b52861
    if (abs_tick & 128) != 0:
        ratio = (ratio * 338111622100601834656805679988414885971) >> 128  # 0xfe5dee046a99a2a811c461f1969c3053
    if (abs_tick & 256) != 0:
        ratio = (ratio * 335954724994790223023589805789778977700) >> 128  # 0xfcbe86c7900a88aedcffc83b479aa3a4
    if (abs_tick & 512) != 0:
        ratio = (ratio * 331682121138379247127172139078559817300) >> 128  # 0xf987a7253ac413176f2b074cf7815e54
    if (abs_tick & 1024) != 0:
        ratio = (ratio * 323299236684853023288211250268160618739) >> 128  # 0xf3392b0822b70005940c7a398e4b70f3
    if (abs_tick & 2048) != 0:
        ratio = (ratio * 307163716377032989948697243942600083929) >> 128  # 0xe7159475a2c29b7443b29c7fa6e889d9
    if (abs_tick & 4096) != 0:
        ratio = (ratio * 277268403626896220162999269216087595045) >> 128  # 0xd097f3bdfd2022b8845ad8f792aa5825
    if (abs_tick & 8192) != 0:
        ratio = (ratio * 225923453940442621947126027127485391333) >> 128  # 0xa9f746462d870fdf8a65dc1f90e061e5
    if (abs_tick & 16384) != 0:
        ratio = (ratio * 149997214084966997727330242082538205943) >> 128  # 0x70d869a156d2a1b890bb3df62baf32f7
    if (abs_tick & 32768) != 0:
        ratio = (ratio * 66119101136024775622716233608466517926) >> 128  # 0x31be135f97d08fd981231505542fcfa6
    if (abs_tick & 65536) != 0:
        ratio = (ratio * 12847376061809297530290974190478138313) >> 128  # 0x9aa508b5b7a84e1c677de54f3e99bc9
    if (abs_tick & 131072) != 0:
        ratio = (ratio * 485053260817066172746253684029974020) >> 128  # 0x5d6af8dedb81196699c329225ee604
    if (abs_tick & 262144) != 0:
        ratio = (ratio * 691415978906521570653435304214168) >> 128  # 0x2216e584f5fa1ea926041bedfe98
    if (abs_tick & 524288) != 0:
        ratio = (ratio * 1404880482679654955896180642) >> 128  # 0x48a170391f7dc42444e8fa2

    if tick > 0:
        ratio = max_value(uint256) // ratio

    # Divide by 1 << 32 rounding up to convert Q128.128 to Q128.96
    return convert((ratio >> 32) + (0 if ratio % (1 << 32) == 0 else 1), uint160)


@internal
@pure
def _mul_div(a: uint256, b: uint256, denominator: uint256) -> uint256:
    # 512-bit multiply [prod1 prod0] = a * b
    mm: uint256 = uint256_mulmod(a, b, max_value(uint256))
    prod0: uint256 = unsafe_mul(a, b)
    prod1: uint256 = unsafe_sub(unsafe_sub(mm, prod0), 1 if mm < prod0 else 0)

    # Handle non-overflow cases, 256 by 256 division
    if prod1 == 0:
        assert denominator > 0
        return unsafe_div(prod0, denominator)

    # Make sure the result is less than 2**256; also prevents denominator == 0
    assert denominator > prod1

    # Make division exact by subtracting the remainder from [prod1 prod0]
    remainder: uint256 = uint256_mulmod(a, b, denominator)
    prod1 = unsafe_sub(prod1, 1 if remainder > prod0 else 0)
    prod0 = unsafe_sub(prod0, remainder)

    # Factor powers of two out of denominator
    twos: uint256 = unsafe_add(unsafe_sub(max_value(uint256), denominator), 1) & denominator
    denom: uint256 = unsafe_div(denominator, twos)

    # Divide [prod1 prod0] by the factors of two
    prod0 = unsafe_div(prod0, twos)

    # Shift in bits from prod1 into prod0 (flip twos to 2**256 / twos)
    twos = unsafe_add(unsafe_div(unsafe_sub(0, twos), twos), 1)
    prod0 |= unsafe_mul(prod1, twos)

    # Invert odd denom mod 2**256 via Newton-Raphson iteration
    inv: uint256 = unsafe_mul(3, denom) ^ 2
    inv = unsafe_mul(inv, unsafe_sub(2, unsafe_mul(denom, inv)))  # mod 2**8
    inv = unsafe_mul(inv, unsafe_sub(2, unsafe_mul(denom, inv)))  # mod 2**16
    inv = unsafe_mul(inv, unsafe_sub(2, unsafe_mul(denom, inv)))  # mod 2**32
    inv = unsafe_mul(inv, unsafe_sub(2, unsafe_mul(denom, inv)))  # mod 2**64
    inv = unsafe_mul(inv, unsafe_sub(2, unsafe_mul(denom, inv)))  # mod 2**128
    inv = unsafe_mul(inv, unsafe_sub(2, unsafe_mul(denom, inv)))  # mod 2**256

    return unsafe_mul(prod0, inv)
