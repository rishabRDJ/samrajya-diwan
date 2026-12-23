import asyncio
import json
import logging
import time

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from diwan.api.market import KEY_INDICES
from diwan.db import redis as redis_store
from diwan.providers import yahoo
from diwan.services import candle_service
from diwan.services.price_store import price_store
from diwan.workers.ist_clock import ist_clock_worker

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stocks", tags=["stocks"])

OPEN_INTERVAL_SECONDS = 1.0
CLOSED_INTERVAL_SECONDS = 60.0
FRESH_THRESHOLD_SECONDS = 10
NIFTY_500_NAME = "NIFTY 500"


async def _load_nifty500_symbols() -> list[str]:
    indices = await redis_store.get_json(KEY_INDICES)
    if not indices:
        raise HTTPException(
            status_code=503,
            detail="no index snapshot in Redis; call /market/refresh first",
        )
    for idx in indices:
        if idx.get("name") == NIFTY_500_NAME:
            return list(idx.get("symbols") or [])
    raise HTTPException(
        status_code=503,
        detail=f"{NIFTY_500_NAME} not present in index snapshot",
    )


def _build_payload(symbols: list[str], full_snapshot: bool) -> dict:
    live_market = bool(ist_clock_worker.market_live)
    last_tick = price_store.last_tick_at
    live_prices = last_tick is not None and (int(time.time()) - last_tick) < FRESH_THRESHOLD_SECONDS
    ohlc = price_store.drain_ohlc()
    if full_snapshot:
        prices = {
            symbol: p.model_dump()
            for symbol in symbols
            if (p := price_store.get(symbol)) is not None
        }
        ohlc = {}
    else:
        prices = {}
    return {
        "live_market": live_market,
        "live_prices": live_prices,
        "prices": prices,
        "ohlc": ohlc,
    }


@router.get("/status")
async def stocks_status(request: Request) -> StreamingResponse:
    """SSE: market + NIFTY 500 prices.

    Cadence: 1s while market is live, 60s when closed.
    """
    symbols = await _load_nifty500_symbols()

    async def event_source():
        full_snapshot = True
        while True:
            if await request.is_disconnected():
                logger.info("SSE client disconnected")
                break
            payload = _build_payload(symbols, full_snapshot=full_snapshot)
            if full_snapshot or payload["ohlc"]:
                yield f"data: {json.dumps(payload)}\n\n"
                full_snapshot = False
            interval = OPEN_INTERVAL_SECONDS if payload["live_market"] else CLOSED_INTERVAL_SECONDS
            await asyncio.sleep(interval)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{symbol}/candles")
async def stock_candles(
    symbol: str,
    interval: str = Query(..., description="One of 5m, 15m, 30m, 1h, 1d"),
    period: str | None = Query(
        None,
        description=(
            "Optional yfinance period, must not exceed the interval's maximum "
            "(5m/15m/30m: 1mo, 1h: 1y, 1d: 2y). Defaults to that maximum."
        ),
    ),
) -> JSONResponse:
    """Chart-ready OHLCV candles for one NIFTY 500 symbol."""
    try:
        payload = await candle_service.get_chart_candles(symbol, interval, period)
    except candle_service.InvalidRange as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except candle_service.SymbolNotAllowed as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except candle_service.IndexSnapshotMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except yahoo.YahooNoData as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except yahoo.YahooRateLimited as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": "60"},
        ) from exc
    except yahoo.YahooUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return JSONResponse(
        content={
            **payload,
            "candles": [c.model_dump() for c in payload["candles"]],
        }
    )
