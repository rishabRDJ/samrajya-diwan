"""Conversions from raw NSE WebSocket payloads to internal models."""

import logging
import time
from datetime import datetime, timedelta, timezone

from diwan.schemas.market_tick import MarketTick, TickerPrice

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
NSE_TIMESTAMP_FORMAT = "%d-%b-%Y %H:%M:%S"
EQ_SERIES = "EQ"


def parse_nse_timestamp(raw: str | None) -> int:
    """Parse NSE's IST timestamp into UTC epoch seconds. Falls back to now."""
    if raw:
        try:
            naive = datetime.strptime(raw, NSE_TIMESTAMP_FORMAT)
            return int(naive.replace(tzinfo=IST).timestamp())
        except ValueError:
            logger.warning("Unparseable NSE timestamp %r; using receive time", raw)
    else:
        logger.warning("Missing NSE timestamp; using receive time")
    return int(time.time())


def to_ticker_price(mt: MarketTick) -> TickerPrice | None:
    """Convert a MarketTick to a TickerPrice. Returns None if not storable."""
    if mt.ltp is None:
        return None
    if mt.series != EQ_SERIES:
        return None
    return TickerPrice(
        symbol=mt.symbol,
        ltp=mt.ltp,
        change=mt.change,
        pchange=mt.pchange,
        volume=mt.volume,
        t=parse_nse_timestamp(mt.timestamp),
    )
