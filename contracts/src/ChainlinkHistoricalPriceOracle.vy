# pragma version ^0.4.0

"""
@notice Reads the last valid Chainlink report at or before a market boundary.
@dev Chainlink proxies expose history by round ID, not timestamp. This adapter
     binary-searches a bounded range of monotonically timestamped rounds and
     probes around small gaps in round IDs. `maxSearchRounds` bounds search
     iterations rather than requiring a linear walk through old reports.
"""


interface IAggregatorV3:
    def decimals() -> uint8: view
    def latestRoundData() -> (uint80, int256, uint256, uint256, uint80): view
    def getRoundData(roundId: uint80) -> (uint80, int256, uint256, uint256, uint80): view


struct PriceObservation:
    priceE18: uint256
    observedAt: uint64
    roundId: uint80


struct HistoricalRound:
    roundId: uint80
    answer: int256
    startedAt: uint256
    updatedAt: uint256


MAX_SEARCH_ROUNDS: public(constant(uint16)) = 256
MAX_FEED_DECIMALS: public(constant(uint8)) = 36
MAX_MISSING_ROUND_GAP: constant(uint8) = 8

feed: public(immutable(address))
sequencerUptimeFeed: public(immutable(address))
feedDecimals: public(immutable(uint8))
sequencerGracePeriod: public(immutable(uint32))
maxSearchRounds: public(immutable(uint16))


@deploy
def __init__(
    feed_: address,
    sequencerUptimeFeed_: address,
    sequencerGracePeriod_: uint32,
    maxSearchRounds_: uint16,
):
    assert feed_.is_contract, "InvalidConfiguration"
    assert (
        sequencerUptimeFeed_ == empty(address) or sequencerUptimeFeed_.is_contract
    ), "InvalidConfiguration"
    assert maxSearchRounds_ > 0 and maxSearchRounds_ <= MAX_SEARCH_ROUNDS, "InvalidConfiguration"
    decimals_: uint8 = staticcall IAggregatorV3(feed_).decimals()
    assert decimals_ <= MAX_FEED_DECIMALS, "InvalidConfiguration"

    feed = feed_
    sequencerUptimeFeed = sequencerUptimeFeed_
    feedDecimals = decimals_
    sequencerGracePeriod = sequencerGracePeriod_
    maxSearchRounds = maxSearchRounds_


@external
@view
def readPrice(boundary: uint64, maxAge: uint32) -> PriceObservation:
    boundary_u256: uint256 = convert(boundary, uint256)
    assert boundary > 0 and boundary_u256 <= block.timestamp and maxAge > 0, "InvalidConfiguration"
    self._check_sequencer()

    latest_round_id: uint80 = 0
    _a: int256 = 0
    _s: uint256 = 0
    _u: uint256 = 0
    _air: uint80 = 0
    latest_round_id, _a, _s, _u, _air = staticcall IAggregatorV3(feed).latestRoundData()
    assert latest_round_id != 0, "NoHistoricalRound"

    selected_round: uint80 = 0
    answer: int256 = 0
    started_at: uint256 = 0
    updated_at: uint256 = 0
    selected_round, answer, started_at, updated_at = self._find_round_at_or_before(
        latest_round_id, boundary
    )

    assert (
        selected_round != 0
        and updated_at != 0
        and updated_at <= block.timestamp
        and updated_at <= convert(max_value(uint64), uint256)
        and started_at != 0
        and started_at <= updated_at
    ), "InvalidRound"
    assert answer > 0, "InvalidPrice"
    assert boundary_u256 - updated_at <= convert(maxAge, uint256), "StalePrice"

    raw_price: uint256 = convert(answer, uint256)
    price_e18: uint256 = 0
    if feedDecimals <= 18:
        scale: uint256 = 10 ** convert(18 - feedDecimals, uint256)
        assert raw_price <= max_value(uint256) // scale, "InvalidPrice"
        price_e18 = raw_price * scale
    else:
        scale: uint256 = 10 ** convert(feedDecimals - 18, uint256)
        price_e18 = raw_price // scale
    assert price_e18 > 0, "InvalidPrice"

    return PriceObservation(
        priceE18=price_e18,
        observedAt=convert(updated_at, uint64),
        roundId=selected_round,
    )


@internal
@view
def _check_sequencer():
    if sequencerUptimeFeed == empty(address):
        return
    _r: uint80 = 0
    answer: int256 = 0
    started_at: uint256 = 0
    _u: uint256 = 0
    _air: uint80 = 0
    _r, answer, started_at, _u, _air = staticcall IAggregatorV3(sequencerUptimeFeed).latestRoundData()
    assert answer == 0, "SequencerDown"
    assert started_at != 0 and started_at <= block.timestamp, "InvalidSequencerData"
    assert (
        block.timestamp - started_at > convert(sequencerGracePeriod, uint256)
    ), "SequencerGracePeriodNotOver"


@internal
@view
def _find_round_at_or_before(
    latest_round_id: uint80,
    boundary: uint64,
) -> (uint80, int256, uint256, uint256):
    boundary_u256: uint256 = convert(boundary, uint256)
    latest_id: uint80 = 0
    latest_answer: int256 = 0
    latest_started_at: uint256 = 0
    latest_updated_at: uint256 = 0
    _air: uint80 = 0
    (
        latest_id,
        latest_answer,
        latest_started_at,
        latest_updated_at,
        _air,
    ) = staticcall IAggregatorV3(feed).latestRoundData()
    assert (
        latest_id == latest_round_id
        and latest_updated_at != 0
        and latest_updated_at <= block.timestamp
    ), "InvalidRound"
    if latest_updated_at <= boundary_u256:
        return (latest_id, latest_answer, latest_started_at, latest_updated_at)

    latest_u256: uint256 = convert(latest_round_id, uint256)
    phase: uint16 = convert(latest_u256 >> 64, uint16)
    low: uint64 = 0
    high: uint64 = convert(latest_u256 & convert(max_value(uint64), uint256), uint64)
    assert high > 1, "NoHistoricalRound"

    best: HistoricalRound = empty(HistoricalRound)
    for _i: uint16 in range(maxSearchRounds, bound=MAX_SEARCH_ROUNDS):
        if high - low <= 1:
            break
        middle: uint64 = low + (high - low) // 2
        found: bool = False
        candidate: HistoricalRound = empty(HistoricalRound)
        found, candidate = self._read_round_near(phase, middle, low + 1, high - 1)
        if not found:
            if high - low <= convert(MAX_MISSING_ROUND_GAP, uint64) + 2:
                return self._scan_remaining_rounds(phase, low, high, boundary, best)
            raise "SearchLimitExceeded"

        candidate_number: uint64 = convert(
            convert(candidate.roundId, uint256) & convert(max_value(uint64), uint256),
            uint64,
        )
        if candidate.updatedAt <= boundary_u256:
            assert candidate_number > low, "SearchLimitExceeded"
            low = candidate_number
            best = candidate
        else:
            assert candidate_number < high, "SearchLimitExceeded"
            high = candidate_number

    assert high - low <= 1, "SearchLimitExceeded"
    assert best.roundId != 0, "NoHistoricalRound"
    return (best.roundId, best.answer, best.startedAt, best.updatedAt)


@internal
@view
def _read_round_near(
    phase: uint16,
    center: uint64,
    lower: uint64,
    upper: uint64,
) -> (bool, HistoricalRound):
    found: bool = False
    candidate: HistoricalRound = empty(HistoricalRound)
    found, candidate = self._try_read_round(phase, center)
    if found:
        return True, candidate

    for d: uint8 in range(1, MAX_MISSING_ROUND_GAP + 1):
        distance: uint64 = convert(d, uint64)
        if center > lower and center - lower >= distance:
            found, candidate = self._try_read_round(phase, center - distance)
            if found:
                return True, candidate
        if upper > center and upper - center >= distance:
            found, candidate = self._try_read_round(phase, center + distance)
            if found:
                return True, candidate
    return False, empty(HistoricalRound)


@internal
@view
def _try_read_round(phase: uint16, round_number: uint64) -> (bool, HistoricalRound):
    if round_number == 0:
        return False, empty(HistoricalRound)
    requested_round_id: uint80 = convert(
        (convert(phase, uint256) << 64) | convert(round_number, uint256),
        uint80,
    )
    success: bool = False
    response: Bytes[160] = b""
    success, response = raw_call(
        feed,
        abi_encode(requested_round_id, method_id=method_id("getRoundData(uint80)")),
        max_outsize=160,
        is_static_call=True,
        revert_on_failure=False,
    )
    if not success or len(response) < 160:
        return False, empty(HistoricalRound)

    returned_round_id: uint80 = 0
    candidate_answer: int256 = 0
    candidate_started_at: uint256 = 0
    candidate_updated_at: uint256 = 0
    _answered_in_round: uint80 = 0
    (
        returned_round_id,
        candidate_answer,
        candidate_started_at,
        candidate_updated_at,
        _answered_in_round,
    ) = abi_decode(response, (uint80, int256, uint256, uint256, uint80))

    assert returned_round_id == requested_round_id, "InvalidRound"
    if candidate_updated_at == 0:
        return False, empty(HistoricalRound)
    assert (
        candidate_updated_at <= block.timestamp and candidate_started_at <= candidate_updated_at
    ), "InvalidRound"
    return (
        True,
        HistoricalRound(
            roundId=returned_round_id,
            answer=candidate_answer,
            startedAt=candidate_started_at,
            updatedAt=candidate_updated_at,
        ),
    )


@internal
@view
def _scan_remaining_rounds(
    phase: uint16,
    low: uint64,
    high: uint64,
    boundary: uint64,
    best: HistoricalRound,
) -> (uint80, int256, uint256, uint256):
    boundary_u256: uint256 = convert(boundary, uint256)
    cursor: uint64 = high
    for _i: uint8 in range(MAX_MISSING_ROUND_GAP + 2):
        if cursor <= low + 1:
            break
        cursor -= 1
        found: bool = False
        candidate: HistoricalRound = empty(HistoricalRound)
        found, candidate = self._try_read_round(phase, cursor)
        if found and candidate.updatedAt <= boundary_u256:
            return (candidate.roundId, candidate.answer, candidate.startedAt, candidate.updatedAt)
    assert best.roundId != 0, "NoHistoricalRound"
    return (best.roundId, best.answer, best.startedAt, best.updatedAt)
