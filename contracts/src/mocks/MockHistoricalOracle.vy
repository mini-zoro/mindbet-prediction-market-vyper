# pragma version ^0.4.0

struct PriceObservation:
    priceE18: uint256
    observedAt: uint64
    roundId: uint80

prices: public(HashMap[uint64, uint256])
observations: public(HashMap[uint64, PriceObservation])
_hasObservation: HashMap[uint64, bool]


@external
def setPrice(boundary: uint64, price: uint256):
    self.prices[boundary] = price
    self.observations[boundary] = PriceObservation(
        priceE18=price,
        observedAt=boundary,
        roundId=0,
    )
    self._hasObservation[boundary] = True


@external
def setObservation(boundary: uint64, priceE18: uint256, observedAt: uint64, roundId: uint80):
    self.prices[boundary] = priceE18
    self.observations[boundary] = PriceObservation(
        priceE18=priceE18,
        observedAt=observedAt,
        roundId=roundId,
    )
    self._hasObservation[boundary] = True


@external
@view
def readPrice(boundary: uint64, sourceConfig: uint32) -> PriceObservation:
    if self._hasObservation[boundary]:
        return self.observations[boundary]
    return PriceObservation(
        priceE18=self.prices[boundary],
        observedAt=boundary,
        roundId=0,
    )
