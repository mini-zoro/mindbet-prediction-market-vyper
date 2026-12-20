# pragma version ^0.4.0

"""
@notice Chainlink AggregatorV3-compatible feed for the Binance-backed demo.
@dev A single configured publisher may append strictly newer source-timestamped rounds.
"""


struct Round:
    answer: int256
    startedAt: uint256
    updatedAt: uint256
    exists: bool


publisher: public(immutable(address))
decimals: public(immutable(uint8))
latestRoundId: public(uint80)
rounds: HashMap[uint80, Round]


event AnswerUpdated:
    current: indexed(int256)
    roundId: indexed(uint256)
    updatedAt: uint256


@deploy
def __init__(publisher_: address):
    assert publisher_ != empty(address), "InvalidReport"
    publisher = publisher_
    decimals = 8


@external
@pure
def description() -> String[64]:
    return "Binance spot BTCUSDT/ETHUSDT (demo feed)"


@external
@pure
def version() -> uint256:
    return 1


@external
def publish(answer: int256, sourceUpdatedAt: uint64):
    assert msg.sender == publisher, "UnauthorizedPublisher"
    updated_at: uint256 = convert(sourceUpdatedAt, uint256)
    assert answer > 0 and sourceUpdatedAt > 0 and updated_at <= block.timestamp, "InvalidReport"
    previous_id: uint80 = self.latestRoundId
    if previous_id != 0:
        assert updated_at > self.rounds[previous_id].updatedAt, "NonMonotonicTimestamp"
    assert previous_id < max_value(uint80), "InvalidReport"

    round_id: uint80 = previous_id + 1
    self.rounds[round_id] = Round(
        answer=answer,
        startedAt=updated_at,
        updatedAt=updated_at,
        exists=True,
    )
    self.latestRoundId = round_id
    log AnswerUpdated(
        current=answer,
        roundId=convert(round_id, uint256),
        updatedAt=updated_at,
    )


@external
@view
def getRoundData(roundId: uint80) -> (uint80, int256, uint256, uint256, uint80):
    round_data: Round = self.rounds[roundId]
    assert round_data.exists, "No data present"
    return (roundId, round_data.answer, round_data.startedAt, round_data.updatedAt, roundId)


@external
@view
def latestRoundData() -> (uint80, int256, uint256, uint256, uint80):
    round_id: uint80 = self.latestRoundId
    round_data: Round = self.rounds[round_id]
    assert round_data.exists, "No data present"
    return (round_id, round_data.answer, round_data.startedAt, round_data.updatedAt, round_id)
