import asyncio
import json
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.market import KEY_INDICES
from app.db import redis as redis_store
from app.services.price_store import price_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stocks", tags=["stocks"])

STREAM_INTERVAL_SECONDS = 1.0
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


@router.get("/tickers/stream")
async def tickers_stream(request: Request) -> StreamingResponse:
    """SSE: emit NIFTY 100 prices from the in-memory store every second."""
    symbols = await _load_nifty100_symbols()

    async def event_source():
        while True:
            if await request.is_disconnected():
                logger.info("SSE client disconnected")
                break
            payload = {
                symbol: price.model_dump()
                for symbol in symbols
                if (price := price_store.get(symbol)) is not None
            }
            yield f"data: {json.dumps(payload)}\n\n"
            await asyncio.sleep(STREAM_INTERVAL_SECONDS)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/tickers")
async def tickers() -> dict:
    """Return the current NIFTY 100 snapshot from the in-memory store."""
    symbols = await _load_nifty100_symbols()
    return {
        symbol: price.model_dump()
        for symbol in symbols
        if (price := price_store.get(symbol)) is not None
    }
