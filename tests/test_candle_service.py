"""Tests for the candle service: validation, cache, single-flight, merge."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from diwan.providers import yahoo
from diwan.schemas.candle import Candle
from diwan.services import candle_service

IST = candle_service.IST


# --- fakes --------------------------------------------------------------------


class FakeRedis:
    def __init__(self):
        self.store: dict[str, object] = {}
        self.ttls: dict[str, int | None] = {}

    async def get_json(self, key):
        return self.store.get(key)

    async def set_json(self, key, value, *, ex=None):
        self.store[key] = value
        self.ttls[key] = ex


@pytest.fixture(autouse=True)
def reset_locks():
    candle_service._locks.clear()
    yield
    candle_service._locks.clear()


@pytest.fixture
def fake_redis(monkeypatch):
    fr = FakeRedis()
    monkeypatch.setattr(candle_service.redis_store, "get_json", fr.get_json)
    monkeypatch.setattr(candle_service.redis_store, "set_json", fr.set_json)
    return fr


def _seed_nifty500(fr: FakeRedis, symbols=("RELIANCE", "TCS")):
    fr.store[candle_service.KEY_INDICES] = [
        {"name": "NIFTY 500", "symbols": list(symbols)}
    ]


def _epoch_ist(y, m, d, hh=0, mm=0) -> int:
    return int(datetime(y, m, d, hh, mm, tzinfo=IST).timestamp())


def _candle(t, v=100):
    return Candle(t=t, o=1.0, h=1.0, l=1.0, c=1.0, v=v)


# --- validation ---------------------------------------------------------------


async def test_rejects_interval_outside_allow_list(fake_redis):
    with pytest.raises(candle_service.InvalidRange):
        await candle_service.get_chart_candles("RELIANCE", "4h")


async def test_rejects_period_longer_than_max(fake_redis):
    _seed_nifty500(fake_redis)
    with pytest.raises(candle_service.InvalidRange):
        await candle_service.get_chart_candles("RELIANCE", "5m", period="3mo")


async def test_default_period_is_interval_max(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    calls = []

    async def fake_get(symbol, interval, period):
        calls.append(period)
        return [_candle(_epoch_ist(2020, 1, 1))]

    monkeypatch.setattr(yahoo, "get_candles", fake_get)
    out = await candle_service.get_chart_candles("RELIANCE", "1h")
    assert out["period"] == candle_service.MAX_PERIOD["1h"]
    assert calls[0] == candle_service.MAX_PERIOD["1h"]


async def test_rejects_unknown_symbol(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis, symbols=("TCS",))
    with pytest.raises(candle_service.SymbolNotAllowed):
        await candle_service.get_chart_candles("RELIANCE", "5m")


async def test_missing_index_snapshot(fake_redis):
    with pytest.raises(candle_service.IndexSnapshotMissing):
        await candle_service.get_chart_candles("RELIANCE", "5m")


# --- cache hit / miss / single flight -----------------------------------------


async def test_history_cache_hit_skips_yahoo(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    today_open = candle_service._today_open_epoch()
    yesterday = today_open - 86_400

    fake_redis.store[candle_service._history_key("RELIANCE", "5m")] = {
        "fetched_at": "2026-12-18T00:00:00Z",
        "candles": [{"t": yesterday, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
    }
    fake_redis.store[candle_service._today_key("RELIANCE", "5m")] = {
        "fetched_at": "2026-12-18T00:00:00Z",
        "candles": [],
    }

    called = {"n": 0}

    async def fake_get(*a, **kw):
        called["n"] += 1
        return []

    monkeypatch.setattr(yahoo, "get_candles", fake_get)
    out = await candle_service.get_chart_candles("RELIANCE", "5m")
    assert called["n"] == 0
    assert out["candles"][0].t == yesterday


async def test_history_write_excludes_today(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    today_open = candle_service._today_open_epoch()

    async def fake_get(symbol, interval, period):
        return [
            _candle(today_open - 7200),
            _candle(today_open - 3600),
            _candle(today_open + 60),  # today — must not be in history cache
        ]

    monkeypatch.setattr(yahoo, "get_candles", fake_get)
    await candle_service.get_chart_candles("RELIANCE", "5m")

    key = candle_service._history_key("RELIANCE", "5m")
    stored = fake_redis.store[key]
    ts_values = [c["t"] for c in stored["candles"]]
    assert all(t < today_open for t in ts_values)


async def test_history_expires_before_next_9am(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    today_open = candle_service._today_open_epoch()

    async def fake_get(symbol, interval, period):
        return [_candle(today_open - 60)]

    monkeypatch.setattr(yahoo, "get_candles", fake_get)
    await candle_service.get_chart_candles("RELIANCE", "5m")
    ttl = fake_redis.ttls[candle_service._history_key("RELIANCE", "5m")]
    assert ttl is not None and 0 < ttl <= 24 * 3600


async def test_single_flight_one_yahoo_call_for_concurrent_misses(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    today_open = candle_service._today_open_epoch()

    call_count = {"n": 0}
    event = asyncio.Event()

    async def fake_get(symbol, interval, period):
        call_count["n"] += 1
        await asyncio.sleep(0.05)  # hold the lock so the second caller queues
        event.set()
        return [_candle(today_open - 3600)]

    monkeypatch.setattr(yahoo, "get_candles", fake_get)

    results = await asyncio.gather(
        *(candle_service._get_history("RELIANCE", "5m") for _ in range(10))
    )
    assert call_count["n"] == 1
    assert all(len(r) == 1 for r in results)


async def test_never_caches_empty_history(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    today_open = candle_service._today_open_epoch()

    async def fake_get(symbol, interval, period):
        return [_candle(today_open + 60)]  # only today → no history

    monkeypatch.setattr(yahoo, "get_candles", fake_get)
    with pytest.raises(yahoo.YahooNoData):
        await candle_service._get_history("RELIANCE", "5m")
    assert candle_service._history_key("RELIANCE", "5m") not in fake_redis.store


async def test_merge_has_no_duplicate_t():
    today_open = candle_service._today_open_epoch()
    history = [_candle(today_open - 60), _candle(today_open - 120)]
    today = [_candle(today_open + 60), _candle(today_open - 60, v=999)]
    merged = candle_service._merge(history, today)
    assert [c.t for c in merged] == sorted({c.t for c in history + today})
    overlap = [c for c in merged if c.t == today_open - 60]
    assert overlap[0].v == 999  # today wins on overlap


async def test_today_live_ttl_60s(monkeypatch, fake_redis):
    _seed_nifty500(fake_redis)
    today_open = candle_service._today_open_epoch()

    async def fake_get(symbol, interval, period):
        return [_candle(today_open + 60)]

    monkeypatch.setattr(yahoo, "get_candles", fake_get)
    monkeypatch.setattr(candle_service.ist_clock_worker, "market_live", True, raising=False)
    await candle_service._get_today("RELIANCE", "5m")
    assert fake_redis.ttls[candle_service._today_key("RELIANCE", "5m")] == 60
