# pragma version ^0.4.0

"""
@notice Mock Chainlink AggregatorV3 feed for unit tests and local Anvil sequencer uptime feed.
"""


struct Round:
    answer: int256
    startedAt: uint256
    updatedAt: uint256
    exists: bool


decimals: public(immutable(uint8))
description: public(String[128])
latestRoundId: public(uint80)
_rounds: HashMap[uint80, Round]


@deploy
def __init__(decimals_: uint8, description_: String[128]):
    decimals = decimals_
    self.description = description_


@external
@pure
def version() -> uint256:
    return 1


@external
def setRound(roundId: uint80, answer: int256, timestamp: uint256):
    self._rounds[roundId] = Round(
        answer=answer,
        startedAt=timestamp,
        updatedAt=timestamp,
        exists=True,
    )
    if roundId > self.latestRoundId:
        self.latestRoundId = roundId


@external
def setRoundFull(roundId: uint80, answer: int256, startedAt: uint256, updatedAt: uint256):
    self._rounds[roundId] = Round(
        answer=answer,
        startedAt=startedAt,
        updatedAt=updatedAt,
        exists=True,
    )
    if roundId > self.latestRoundId:
        self.latestRoundId = roundId


@external
def setLatestRoundId(roundId: uint80):
    self.latestRoundId = roundId


@external
@view
def getRoundData(roundId: uint80) -> (uint80, int256, uint256, uint256, uint80):
    round_data: Round = self._rounds[roundId]
    assert round_data.exists, "No data present"
    return (roundId, round_data.answer, round_data.startedAt, round_data.updatedAt, roundId)


@external
@view
def latestRoundData() -> (uint80, int256, uint256, uint256, uint80):
    round_id: uint80 = self.latestRoundId
    round_data: Round = self._rounds[round_id]
    assert round_data.exists, "No data present"
    return (round_id, round_data.answer, round_data.startedAt, round_data.updatedAt, round_id)
