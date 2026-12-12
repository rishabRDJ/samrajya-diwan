import asyncio
import json
import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.market import KEY_INDICES
from app.db import redis as redis_store
from app.services.price_store import price_store
from app.workers.ist_clock import ist_clock_worker

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stocks", tags=["stocks"])

OPEN_INTERVAL_SECONDS = 1.0
CLOSED_INTERVAL_SECONDS = 60.0
FRESH_THRESHOLD_SECONDS = 10
NIFTY_100_NAME = "NIFTY 100"


async def _load_nifty100_symbols() -> list[str]:
    indices = await redis_store.get_json(KEY_INDICES)
    if not indices:
        raise HTTPException(
            status_code=503,
            detail="no index snapshot in Redis; call /market/refresh first",
        )
    for idx in indices:
        if idx.get("name") == NIFTY_100_NAME:
            return list(idx.get("symbols") or [])
    raise HTTPException(
        status_code=503,
        detail=f"{NIFTY_100_NAME} not present in index snapshot",
    )


def _build_payload(symbols: list[str]) -> dict:
    live_market = bool(ist_clock_worker.market_live)
    last_tick = price_store.last_tick_at
    live_prices = (
        last_tick is not None
        and (int(time.time()) - last_tick) < FRESH_THRESHOLD_SECONDS
    )
    prices = {
        symbol: p.model_dump()
        for symbol in symbols
        if (p := price_store.get(symbol)) is not None
    }
    return {
        "live_market": live_market,
        "live_prices": live_prices,
        "prices": prices,
    }


@router.get("/status")
async def stocks_status(request: Request) -> StreamingResponse:
    """SSE: market + NIFTY 100 prices.

    Cadence: 1s while market is live, 60s when closed.
    """
    symbols = await _load_nifty100_symbols()

    async def event_source():
        while True:
            if await request.is_disconnected():
                logger.info("SSE client disconnected")
                break
            payload = _build_payload(symbols)
            yield f"data: {json.dumps(payload)}\n\n"
            interval = (
                OPEN_INTERVAL_SECONDS
                if payload["live_market"]
                else CLOSED_INTERVAL_SECONDS
            )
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
