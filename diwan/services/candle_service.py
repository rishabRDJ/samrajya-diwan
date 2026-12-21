from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

from diwan.api.market import KEY_INDICES
from diwan.db import redis as redis_store
from diwan.providers import yahoo
from diwan.providers.nse_indices import utc_now_z
from diwan.schemas.candle import Candle
from diwan.workers.ist_clock import ist_clock_worker

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
NIFTY500_NAME = "NIFTY 500"
SOURCE_NAME = "yahoo"
TODAY_LIVE_TTL_SECONDS = 60
NEXT_REFRESH_HOUR_IST = 9  # candles cached until the next 09:00 IST

ALLOWED_INTERVALS: tuple[str, ...] = ("5m", "15m", "30m", "1h", "1d")

MAX_PERIOD: dict[str, str] = {
    "5m": "1mo",
    "15m": "1mo",
    "30m": "1mo",
    "1h": "1y",
    "1d": "2y",
}

# All yfinance period strings we accept, mapped to an approximate timedelta so
# the merged list can be sliced to "now - period". The ranking is also used
# to check "period <= MAX_PERIOD[interval]".
_PERIOD_DELTA: dict[str, timedelta] = {
    "1d": timedelta(days=1),
    "5d": timedelta(days=5),
    "1mo": timedelta(days=31),
    "3mo": timedelta(days=93),
    "6mo": timedelta(days=186),
    "1y": timedelta(days=366),
    "2y": timedelta(days=732),
}
_PERIOD_RANK = {p: i for i, p in enumerate(_PERIOD_DELTA)}


class CandleServiceError(Exception):
    """Base class for service errors."""


class SymbolNotAllowed(CandleServiceError):
    """Symbol is not in the current NIFTY 500 snapshot."""


class InvalidRange(CandleServiceError):
    """Interval or period is not accepted by this service."""


class IndexSnapshotMissing(CandleServiceError):
    """The NIFTY 500 snapshot is not in Redis; /market/refresh has not run."""


# --- in-process single-flight -------------------------------------------------

_locks: dict[str, asyncio.Lock] = {}
_locks_guard = asyncio.Lock()


async def _lock_for(key: str) -> asyncio.Lock:
    async with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _locks[key] = lock
        return lock


# --- time helpers -------------------------------------------------------------


def _ist_now() -> datetime:
    return datetime.now(IST)


def _today_open_epoch(now_ist: datetime | None = None) -> int:
    """00:00 IST of today, as a UTC epoch second."""
    now = now_ist or _ist_now()
    midnight = datetime.combine(now.date(), time(0, 0), tzinfo=IST)
    return int(midnight.timestamp())


def _seconds_until_next_9am_ist(now_ist: datetime | None = None) -> int:
    now = now_ist or _ist_now()
    today_9am = datetime.combine(now.date(), time(NEXT_REFRESH_HOUR_IST, 0), tzinfo=IST)
    nxt = today_9am if now < today_9am else today_9am + timedelta(days=1)
    return max(1, int((nxt - now).total_seconds()))


# --- validation ---------------------------------------------------------------


def _resolve_period(interval: str, period: str | None) -> str:
    if interval not in ALLOWED_INTERVALS:
        raise InvalidRange(
            f"interval {interval!r} is not allowed; "
            f"use one of {ALLOWED_INTERVALS}"
        )
    chosen = period or MAX_PERIOD[interval]
    if chosen not in _PERIOD_RANK:
        raise InvalidRange(f"period {chosen!r} is not a valid yfinance period")
    max_allowed = MAX_PERIOD[interval]
    if _PERIOD_RANK[chosen] > _PERIOD_RANK[max_allowed]:
        raise InvalidRange(
            f"period {chosen!r} exceeds the maximum {max_allowed!r} for interval {interval!r}"
        )
    return chosen


async def _require_nifty500_member(symbol: str) -> None:
    indices = await redis_store.get_json(KEY_INDICES)
    if not indices:
        raise IndexSnapshotMissing(
            "no index snapshot in Redis; call /market/refresh first"
        )
    allowed: set[str] | None = None
    for idx in indices:
        if idx.get("name") == NIFTY500_NAME:
            allowed = {s.upper() for s in idx.get("symbols") or []}
            break
    if allowed is None:
        raise IndexSnapshotMissing(f"{NIFTY500_NAME} missing from snapshot")
    if symbol not in allowed:
        raise SymbolNotAllowed(f"{symbol!r} is not in {NIFTY500_NAME}")


# --- Redis <-> Candle serialization -------------------------------------------


def _history_key(symbol: str, interval: str) -> str:
    return f"market:candles:{symbol}:{interval}"


def _today_key(symbol: str, interval: str) -> str:
    return f"market:candles:{symbol}:{interval}:today"


def _candles_from_cache(blob: dict | None) -> list[Candle]:
    if not blob:
        return []
    return [Candle(**c) for c in blob.get("candles") or []]


def _candles_to_cache(candles: list[Candle]) -> dict:
    return {
        "fetched_at": utc_now_z(),
        "candles": [c.model_dump() for c in candles],
    }


# --- history / today fetchers -------------------------------------------------


async def _get_history(symbol: str, interval: str) -> list[Candle]:
    key = _history_key(symbol, interval)
    cached = await redis_store.get_json(key)
    if cached is not None:
        return _candles_from_cache(cached)

    lock = await _lock_for(key)
    async with lock:
        cached = await redis_store.get_json(key)
        if cached is not None:
            return _candles_from_cache(cached)

        today_open = _today_open_epoch()
        full = await yahoo.get_candles(symbol, interval, MAX_PERIOD[interval])
        history = [c for c in full if c.t < today_open]
        if not history:
            # Do not cache an empty list — it would hide data until tomorrow.
            raise yahoo.YahooNoData(
                f"{symbol}: no history before today for interval {interval}"
            )
        await redis_store.set_json(
            key,
            _candles_to_cache(history),
            ex=_seconds_until_next_9am_ist(),
        )
        return history


async def _get_today(symbol: str, interval: str) -> list[Candle]:
    key = _today_key(symbol, interval)
    cached = await redis_store.get_json(key)
    if cached is not None:
        return _candles_from_cache(cached)

    lock = await _lock_for(key)
    async with lock:
        cached = await redis_store.get_json(key)
        if cached is not None:
            return _candles_from_cache(cached)

        today_open = _today_open_epoch()
        try:
            day = await yahoo.get_candles(symbol, interval, "1d")
        except yahoo.YahooNoData:
            # Before 09:15 IST or a holiday: no today candles is normal.
            return []

        today = [c for c in day if c.t >= today_open]
        if not today:
            return []

        ttl = (
            TODAY_LIVE_TTL_SECONDS
            if bool(ist_clock_worker.market_live)
            else _seconds_until_next_9am_ist()
        )
        await redis_store.set_json(key, _candles_to_cache(today), ex=ttl)
        return today


# --- merge and slice ----------------------------------------------------------


def _merge(history: list[Candle], today: list[Candle]) -> list[Candle]:
    """Return history + today sorted by t with no duplicate t."""
    seen: dict[int, Candle] = {}
    for c in history:
        seen[c.t] = c
    for c in today:  # today wins on any overlap
        seen[c.t] = c
    return [seen[t] for t in sorted(seen)]


def _slice_to_period(candles: list[Candle], period: str) -> list[Candle]:
    cutoff = int((datetime.now(timezone.utc) - _PERIOD_DELTA[period]).timestamp())
    return [c for c in candles if c.t >= cutoff]


# --- public entry point -------------------------------------------------------


async def get_chart_candles(
    symbol: str,
    interval: str,
    period: str | None = None,
) -> dict:
    """Return chart-ready candles for one NSE symbol and interval.

    Args:
        symbol: case-insensitive NSE ticker (e.g. "reliance").
        interval: one of ALLOWED_INTERVALS.
        period: optional yfinance period; defaults to MAX_PERIOD[interval].

    Returns:
        {symbol, interval, period, source, fetched_at, candles[]}.

    Raises:
        InvalidRange, SymbolNotAllowed, IndexSnapshotMissing,
        yahoo.YahooNoData, yahoo.YahooRateLimited, yahoo.YahooUnavailable.
    """
    sym = symbol.strip().upper()
    resolved_period = _resolve_period(interval, period)
    await _require_nifty500_member(sym)

    history = await _get_history(sym, interval)
    today = await _get_today(sym, interval)
    merged = _merge(history, today)
    sliced = _slice_to_period(merged, resolved_period)

    return {
        "symbol": sym,
        "interval": interval,
        "period": resolved_period,
        "source": SOURCE_NAME,
        "fetched_at": utc_now_z(),
        "candles": sliced,
    }


__all__ = [
    "ALLOWED_INTERVALS",
    "MAX_PERIOD",
    "CandleServiceError",
    "SymbolNotAllowed",
    "InvalidRange",
    "IndexSnapshotMissing",
    "get_chart_candles",
]
