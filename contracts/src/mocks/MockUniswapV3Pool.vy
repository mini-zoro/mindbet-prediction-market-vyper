# pragma version ^0.4.0

"""
@notice Mock Uniswap V3 pool with token0/token1 getters for unit tests and local Anvil deployment.
"""


token0: public(address)
token1: public(address)
olderTickCumulative: public(int56)
newerTickCumulative: public(int56)
olderLiquidityCumulative: public(uint160)
newerLiquidityCumulative: public(uint160)
checkOffsets: public(bool)
expectedStartAgo: public(uint32)
expectedEndAgo: public(uint32)


@deploy
def __init__(token0_: address, token1_: address):
    self.token0 = token0_
    self.token1 = token1_


@external
def setTokens(token0_: address, token1_: address):
    self.token0 = token0_
    self.token1 = token1_


@external
def setExpectedOffsets(startAgo: uint32, endAgo: uint32):
    self.checkOffsets = True
    self.expectedStartAgo = startAgo
    self.expectedEndAgo = endAgo


@external
def setObservation(
    olderTick: int56,
    newerTick: int56,
    olderLiquidity: uint160,
    newerLiquidity: uint160,
):
    self.olderTickCumulative = olderTick
    self.newerTickCumulative = newerTick
    self.olderLiquidityCumulative = olderLiquidity
    self.newerLiquidityCumulative = newerLiquidity


@external
@view
def observe(secondsAgos: DynArray[uint32, 16]) -> (DynArray[int56, 2], DynArray[uint160, 2]):
    assert len(secondsAgos) == 2, "two observations"
    if self.checkOffsets:
        assert (
            secondsAgos[0] == self.expectedStartAgo and secondsAgos[1] == self.expectedEndAgo
        ), "wrong boundary"
    ticks: DynArray[int56, 2] = [self.olderTickCumulative, self.newerTickCumulative]
    liquidities: DynArray[uint160, 2] = [
        self.olderLiquidityCumulative,
        self.newerLiquidityCumulative,
    ]
    return ticks, liquidities
