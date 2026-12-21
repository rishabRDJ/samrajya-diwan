from __future__ import annotations

import asyncio
import logging
import math
import time

import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from diwan.schemas.candle import Candle

logger = logging.getLogger(__name__)

NSE_SUFFIX = ".NS"


class YahooError(Exception):
    """Base class for Yahoo provider errors."""


class YahooNoData(YahooError):
    """Yahoo returned an empty result for the requested symbol/interval/period."""


class YahooRateLimited(YahooError):
    """Yahoo rate-limited the request."""


class YahooUnavailable(YahooError):
    """Yahoo timed out or failed for any other reason."""


def _fetch_history(symbol: str, interval: str, period: str):
    """Blocking yfinance call. Runs in a worker thread."""
    ticker = yf.Ticker(f"{symbol}{NSE_SUFFIX}")
    return ticker.history(
        interval=interval,
        period=period,
        auto_adjust=False,
        prepost=False,
        actions=False,
        timeout=10,
    )


def _dataframe_to_candles(df) -> list[Candle]:
    """Convert a yfinance history DataFrame to a list of Candle.

    Drops rows with NaN in Open/High/Low/Close. Volume NaN becomes 0.
    The DataFrame index is tz-aware; `.timestamp()` returns a correct UTC
    epoch regardless of the index's local timezone. For 1d bars Yahoo
    timestamps midnight in exchange time (00:00 IST = 18:30 UTC the day
    before); the future live candle builder must keep the same convention.
    """
    if df is None or df.empty:
        return []

    price_cols = ("Open", "High", "Low", "Close")
    df = df.dropna(subset=list(price_cols))

    out: list[Candle] = []
    for ts, row in df.iterrows():
        volume_raw = row["Volume"]
        volume = 0 if volume_raw is None or (isinstance(volume_raw, float) and math.isnan(volume_raw)) else int(volume_raw)
        out.append(
            Candle(
                t=int(ts.timestamp()),
                o=float(row["Open"]),
                h=float(row["High"]),
                l=float(row["Low"]),
                c=float(row["Close"]),
                v=volume,
            )
        )
    return out


async def get_candles(symbol: str, interval: str, period: str) -> list[Candle]:
    """Fetch OHLCV candles for an NSE symbol from Yahoo Finance.

    Args:
        symbol: NSE ticker without exchange suffix (e.g. "RELIANCE"). The
            ".NS" suffix is added inside this module; callers pass the plain
            symbol.
        interval: yfinance interval string (e.g. "5m", "1d").
        period: yfinance period string (e.g. "1mo", "1y").

    Validation of symbol/interval/period belongs to the service layer; this
    function only talks to Yahoo and translates the result.

    Raises:
        YahooNoData: Yahoo returned no bars.
        YahooRateLimited: Yahoo rate-limited the request.
        YahooUnavailable: timeout or any other request failure.
    """
    sym = symbol.strip().upper()
    started = time.perf_counter()

    try:
        df = await asyncio.to_thread(_fetch_history, sym, interval, period)
    except YFRateLimitError as exc:
        raise YahooRateLimited(f"{sym}: rate-limited by Yahoo") from exc
    except TimeoutError as exc:
        raise YahooUnavailable(f"{sym}: Yahoo timed out") from exc
    except Exception as exc:  # yfinance wraps requests errors in many shapes
        raise YahooUnavailable(f"{sym}: {type(exc).__name__}: {exc}") from exc

    candles = _dataframe_to_candles(df)
    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    logger.info(
        "yahoo candles fetched",
        extra={
            "symbol": sym,
            "interval": interval,
            "period": period,
            "rows": len(candles),
            "duration_ms": duration_ms,
        },
    )

    if not candles:
        raise YahooNoData(f"{sym}: no candles for interval={interval} period={period}")
    return candles


__all__ = [
    "YahooError",
    "YahooNoData",
    "YahooRateLimited",
    "YahooUnavailable",
    "get_candles",
]
