# pragma version ^0.4.0

statuses: public(HashMap[bytes32, uint8])
starts: public(HashMap[bytes32, uint64])
cutoffs: public(HashMap[bytes32, uint64])
yesTokens: public(HashMap[bytes32, uint256])
noTokens: public(HashMap[bytes32, uint256])


@external
def setMarket(marketId: bytes32, yesToken: uint256, noToken: uint256, cutoff: uint64):
    self.statuses[marketId] = 2
    self.starts[marketId] = convert(block.timestamp, uint64)
    self.cutoffs[marketId] = cutoff
    self.yesTokens[marketId] = yesToken
    self.noTokens[marketId] = noToken


@external
def setPreOpenMarket(
    marketId: bytes32, yesToken: uint256, noToken: uint256, start: uint64, cutoff: uint64
):
    self.statuses[marketId] = 1
    self.starts[marketId] = start
    self.cutoffs[marketId] = cutoff
    self.yesTokens[marketId] = yesToken
    self.noTokens[marketId] = noToken


@external
@view
def getTradeConfig(marketId: bytes32) -> (uint8, uint64, uint64, uint256, uint256):
    return (
        self.statuses[marketId],
        self.starts[marketId],
        self.cutoffs[marketId],
        self.yesTokens[marketId],
        self.noTokens[marketId],
    )
