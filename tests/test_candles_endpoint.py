"""End-to-end tests for GET /stocks/{symbol}/candles.

The service is overridden with an in-process fake so no yfinance or Redis
call is made.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from diwan.main import app
from diwan.providers import yahoo
from diwan.schemas.candle import Candle
from diwan.services import candle_service


@pytest.fixture
def client():
    return TestClient(app)


def _ok_payload():
    return {
        "symbol": "RELIANCE",
        "interval": "5m",
        "period": "1mo",
        "source": "yahoo",
        "fetched_at": "2026-12-18T00:00:00Z",
        "candles": [Candle(t=1797551100, o=1, h=1, l=1, c=1, v=100)],
    }


async def test_ok(monkeypatch, client):
    async def fake(symbol, interval, period):
        return _ok_payload()

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/reliance/candles?interval=5m")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "RELIANCE"
    assert body["source"] == "yahoo"
    assert body["candles"][0] == {"t": 1797551100, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 100}


async def test_bad_interval_returns_400(monkeypatch, client):
    async def fake(symbol, interval, period):
        raise candle_service.InvalidRange("interval 4h not allowed")

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/RELIANCE/candles?interval=4h")
    assert resp.status_code == 400


async def test_bad_period_returns_400(monkeypatch, client):
    async def fake(symbol, interval, period):
        raise candle_service.InvalidRange("period 3mo exceeds 1mo")

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/RELIANCE/candles?interval=5m&period=3mo")
    assert resp.status_code == 400


async def test_unknown_symbol_returns_404(monkeypatch, client):
    async def fake(symbol, interval, period):
        raise candle_service.SymbolNotAllowed("not in NIFTY 500")

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/UNKNOWN/candles?interval=5m")
    assert resp.status_code == 404


async def test_missing_interval_returns_422(client):
    resp = client.get("/stocks/RELIANCE/candles")
    assert resp.status_code == 422


async def test_yahoo_unavailable_returns_502(monkeypatch, client):
    async def fake(symbol, interval, period):
        raise yahoo.YahooUnavailable("timeout")

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/RELIANCE/candles?interval=5m")
    assert resp.status_code == 502


async def test_rate_limit_returns_503_with_retry_after(monkeypatch, client):
    async def fake(symbol, interval, period):
        raise yahoo.YahooRateLimited("slow down")

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/RELIANCE/candles?interval=5m")
    assert resp.status_code == 503
    assert resp.headers.get("retry-after") == "60"


async def test_index_snapshot_missing_returns_503(monkeypatch, client):
    async def fake(symbol, interval, period):
        raise candle_service.IndexSnapshotMissing("run /market/refresh")

    monkeypatch.setattr(candle_service, "get_chart_candles", fake)
    resp = client.get("/stocks/RELIANCE/candles?interval=5m")
    assert resp.status_code == 503
