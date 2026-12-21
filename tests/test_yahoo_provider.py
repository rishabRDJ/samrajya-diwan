"""Tests for the Yahoo provider.

Everything here monkeypatches yfinance; no network call is ever made.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from diwan.providers import yahoo

IST = timezone(timedelta(hours=5, minutes=30))


class _FakeTicker:
    """Replacement for yf.Ticker that records the call and returns a fixed DF."""

    last_init_symbol: str | None = None
    last_call_kwargs: dict | None = None

    def __init__(self, result, raise_exc: Exception | None = None):
        self._result = result
        self._raise = raise_exc

    def __call__(self, symbol):
        type(self).last_init_symbol = symbol
        return self

    def history(self, **kwargs):
        type(self).last_call_kwargs = kwargs
        if self._raise is not None:
            raise self._raise
        return self._result


def _df(rows):
    """Build a DataFrame indexed by tz-aware timestamps."""
    idx = pd.DatetimeIndex([r["ts"] for r in rows])
    return pd.DataFrame(
        {
            "Open": [r.get("o") for r in rows],
            "High": [r.get("h") for r in rows],
            "Low": [r.get("l") for r in rows],
            "Close": [r.get("c") for r in rows],
            "Volume": [r.get("v") for r in rows],
        },
        index=idx,
    )


def _install(monkeypatch, result=None, exc=None):
    fake = _FakeTicker(result, raise_exc=exc)
    monkeypatch.setattr(yahoo.yf, "Ticker", fake)
    return fake


async def test_appends_ns_suffix(monkeypatch):
    _install(
        monkeypatch,
        _df([{"ts": pd.Timestamp("2026-12-18 09:15", tz=IST), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10}]),
    )
    await yahoo.get_candles("reliance", "5m", "1mo")
    assert _FakeTicker.last_init_symbol == "RELIANCE.NS"


async def test_calls_yfinance_with_fixed_kwargs(monkeypatch):
    _install(
        monkeypatch,
        _df([{"ts": pd.Timestamp("2026-12-18 09:15", tz=IST), "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]),
    )
    await yahoo.get_candles("RELIANCE", "5m", "1mo")
    kw = _FakeTicker.last_call_kwargs
    assert kw["interval"] == "5m"
    assert kw["period"] == "1mo"
    assert kw["auto_adjust"] is False
    assert kw["prepost"] is False
    assert kw["actions"] is False
    assert kw["timeout"] == 10


async def test_runs_off_the_event_loop(monkeypatch):
    captured = {}

    async def fake_to_thread(func, *args, **kwargs):
        captured["ran"] = True
        return func(*args, **kwargs)

    monkeypatch.setattr(yahoo.asyncio, "to_thread", fake_to_thread)
    _install(
        monkeypatch,
        _df([{"ts": pd.Timestamp("2026-12-18 09:15", tz=IST), "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]),
    )
    await yahoo.get_candles("RELIANCE", "5m", "1mo")
    assert captured["ran"] is True


async def test_converts_ist_timestamp_to_utc_epoch(monkeypatch):
    # 2026-12-18 09:15 IST == 2026-12-18 03:45 UTC == epoch 1797551100
    expected = int(datetime(2026, 12, 18, 9, 15, tzinfo=IST).timestamp())
    _install(
        monkeypatch,
        _df([{"ts": pd.Timestamp("2026-12-18 09:15", tz=IST), "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 100}]),
    )
    out = await yahoo.get_candles("RELIANCE", "5m", "1mo")
    assert out[0].t == expected


async def test_daily_timestamp_keeps_midnight_ist(monkeypatch):
    # 2026-12-18 00:00 IST == 2026-12-17 18:30 UTC == epoch 1797532200
    expected = int(datetime(2026, 12, 18, 0, 0, tzinfo=IST).timestamp())
    assert expected == 1797532200
    _install(
        monkeypatch,
        _df([{"ts": pd.Timestamp("2026-12-18 00:00", tz=IST), "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 100}]),
    )
    out = await yahoo.get_candles("RELIANCE", "1d", "2y")
    assert out[0].t == expected


async def test_drops_rows_with_nan_prices(monkeypatch):
    _install(
        monkeypatch,
        _df([
            {"ts": pd.Timestamp("2026-12-18 09:15", tz=IST), "o": 1, "h": 1, "l": 1, "c": 1, "v": 10},
            {"ts": pd.Timestamp("2026-12-18 09:20", tz=IST), "o": 1, "h": 1, "l": 1, "c": math.nan, "v": 10},
            {"ts": pd.Timestamp("2026-12-18 09:25", tz=IST), "o": 2, "h": 2, "l": 2, "c": 2, "v": 20},
        ]),
    )
    out = await yahoo.get_candles("RELIANCE", "5m", "1mo")
    assert len(out) == 2
    assert out[0].c == 1
    assert out[1].c == 2


async def test_nan_volume_becomes_zero(monkeypatch):
    _install(
        monkeypatch,
        _df([
            {"ts": pd.Timestamp("2026-12-18 09:15", tz=IST), "o": 1, "h": 1, "l": 1, "c": 1, "v": math.nan},
        ]),
    )
    out = await yahoo.get_candles("RELIANCE", "5m", "1mo")
    assert out[0].v == 0


async def test_empty_result_raises_nodata(monkeypatch):
    _install(monkeypatch, pd.DataFrame())
    with pytest.raises(yahoo.YahooNoData):
        await yahoo.get_candles("RELIANCE", "5m", "1mo")


async def test_rate_limit_raises_rate_limited(monkeypatch):
    from yfinance.exceptions import YFRateLimitError

    _install(monkeypatch, None, exc=YFRateLimitError())
    with pytest.raises(yahoo.YahooRateLimited):
        await yahoo.get_candles("RELIANCE", "5m", "1mo")


async def test_timeout_raises_unavailable(monkeypatch):
    _install(monkeypatch, None, exc=TimeoutError("slow"))
    with pytest.raises(yahoo.YahooUnavailable):
        await yahoo.get_candles("RELIANCE", "5m", "1mo")


async def test_other_errors_raise_unavailable(monkeypatch):
    _install(monkeypatch, None, exc=RuntimeError("boom"))
    with pytest.raises(yahoo.YahooUnavailable):
        await yahoo.get_candles("RELIANCE", "5m", "1mo")
