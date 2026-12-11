"""In-memory store of latest ticker prices, keyed by symbol.

Single process-wide instance (`price_store`). Both the WS handler and the
API endpoints import the same object.
"""

from app.schemas.market_tick import TickerPrice


class PriceStore:
    def __init__(self) -> None:
        self._prices: dict[str, TickerPrice] = {}

    def write(self, price: TickerPrice) -> None:
        self._prices[price.symbol] = price

    def get(self, symbol: str) -> TickerPrice | None:
        return self._prices.get(symbol)

    def read(self, symbols: list[str]) -> list[TickerPrice]:
        return [p for s in symbols if (p := self._prices.get(s)) is not None]

    def all(self) -> dict[str, TickerPrice]:
        return dict(self._prices)

    def __len__(self) -> int:
        return len(self._prices)


price_store = PriceStore()
