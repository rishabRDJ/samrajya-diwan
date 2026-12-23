"""In-memory store of latest ticker prices, keyed by symbol.

Single process-wide instance (`price_store`). Both the WS handler and the
API endpoints import the same object.

Also tracks `last_tick_at` (epoch seconds of the most recent WS write) so
the SSE layer can report `live_prices`. Hydration from Redis on startup
does not touch `last_tick_at`: hydrated data is not "live" until a real
tick arrives.
"""

import logging
import time

from diwan.schemas.market_tick import TickerPrice

logger = logging.getLogger(__name__)


class PriceStore:
    def __init__(self) -> None:
        self._prices: dict[str, TickerPrice] = {}
        self._ohlc: dict[str, dict[str, float | int | None]] = {}
        self.last_tick_at: int | None = None

    def write(self, price: TickerPrice) -> None:
        self._prices[price.symbol] = price
        self.last_tick_at = int(time.time())
        bucket = self._ohlc.get(price.symbol)
        if bucket is None:
            self._ohlc[price.symbol] = {
                "o": price.ltp,
                "h": price.ltp,
                "l": price.ltp,
                "c": price.ltp,
                "change": price.change,
                "pchange": price.pchange,
                "volume": price.volume,
                "t": price.t,
            }
        else:
            if price.ltp > bucket["h"]:
                bucket["h"] = price.ltp
            if price.ltp < bucket["l"]:
                bucket["l"] = price.ltp
            bucket["c"] = price.ltp
            bucket["change"] = price.change
            bucket["pchange"] = price.pchange
            bucket["volume"] = price.volume
            bucket["t"] = price.t

    def drain_ohlc(self) -> dict[str, dict[str, float | int | None]]:
        """Return the OHLC bucket for the window since the last drain and clear it."""
        drained = self._ohlc
        self._ohlc = {}
        return drained

    def load(self, mapping: dict[str, str]) -> int:
        """Rehydrate from Redis hash. Does not update last_tick_at."""
        loaded = 0
        for symbol, raw in mapping.items():
            try:
                self._prices[symbol] = TickerPrice.model_validate_json(raw)
                loaded += 1
            except Exception as exc:
                logger.warning("Skip hydrating %s: %s", symbol, exc)
        return loaded

    def get(self, symbol: str) -> TickerPrice | None:
        return self._prices.get(symbol)

    def read(self, symbols: list[str]) -> list[TickerPrice]:
        return [p for s in symbols if (p := self._prices.get(s)) is not None]

    def all(self) -> dict[str, TickerPrice]:
        return dict(self._prices)

    def __len__(self) -> int:
        return len(self._prices)


price_store = PriceStore()
