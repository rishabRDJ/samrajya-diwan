"""NSE indices WebSocket client managed by the FastAPI lifespan."""

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from urllib.parse import quote

import websockets

from app.providers.nse_parse import to_ticker_price
from app.schemas.market_tick import MarketTick
from app.services.price_store import price_store

logger = logging.getLogger(__name__)

NSE_WS_HOST = "wss://streamer.nseindia.com"
ORIGIN = "https://www.nseindia.in"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36"
)
DEFAULT_INDEX = "NIFTY 500"
RECONNECT_DELAY_SECONDS = 10
POST_CLOSE_DELAY_SECONDS = 60
IST = timezone(timedelta(hours=5, minutes=30))
MARKET_CLOSE_IST = time(15, 30)


def _build_url(index: str) -> str:
    return f"{NSE_WS_HOST}/streams/indices/high/{quote(index)}"


def _current_delay_seconds() -> int:
    """10s during 9:15-15:30 IST, 60s after 15:30 (post-close) or before open."""
    now_ist = datetime.now(IST).time()
    if now_ist >= MARKET_CLOSE_IST:
        return POST_CLOSE_DELAY_SECONDS
    return RECONNECT_DELAY_SECONDS


class NseWebSocketClient:
    def __init__(self, index: str = DEFAULT_INDEX) -> None:
        self._index = index
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = None
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="nse-ws-client")
        logger.info("NSE WebSocket client started for %s", self._index)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        self._task.cancel()
        try:
            await self._task
        except (asyncio.CancelledError, Exception):
            pass
        self._task = None
        logger.info("NSE WebSocket client stopped")

    async def _run(self) -> None:
        url = _build_url(self._index)
        headers = {"Origin": ORIGIN, "User-Agent": USER_AGENT}
        attempt = 0
        while not self._stop.is_set():
            attempt += 1
            delay = _current_delay_seconds()
            disconnect_reason = "unknown"
            if attempt == 1:
                logger.info(
                    "NSE WS first connection attempt to %s", self._index
                )
            else:
                logger.info(
                    "NSE WS reconnection attempt #%d to %s", attempt, self._index
                )
            try:
                async with websockets.connect(
                    url,
                    additional_headers=headers,
                    ping_interval=None,
                    max_size=None,
                ) as ws:
                    logger.info(
                        "NSE WS connected (attempt #%d) to %s", attempt, self._index
                    )
                    while not self._stop.is_set():
                        try:
                            message = await asyncio.wait_for(
                                ws.recv(), timeout=delay
                            )
                        except asyncio.TimeoutError:
                            disconnect_reason = f"idle >{delay}s"
                            logger.warning(
                                "NSE WS idle >%ss; forcing reconnect", delay
                            )
                            break
                        await self._handle_message(message)
                    else:
                        disconnect_reason = "stop requested"
            except asyncio.CancelledError:
                logger.info("NSE WS connection cancelled")
                raise
            except Exception as exc:
                disconnect_reason = f"error: {exc}"
                logger.warning("NSE WebSocket error: %s", exc)
            logger.info(
                "NSE WS connection ended (attempt #%d, reason=%s)",
                attempt,
                disconnect_reason,
            )
            if self._stop.is_set():
                break
            if not self._should_reconnect():
                logger.info("Market not live; stopping reconnect loop")
                break
            logger.info("NSE WS will reconnect in %ss", delay)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def _should_reconnect(self) -> bool:
        # Lazy import avoids circular import with app.workers.ist_clock.
        from app.workers.ist_clock import ist_clock_worker

        return ist_clock_worker.market_live

    async def _handle_message(self, message: str | bytes) -> None:
        try:
            tick = MarketTick.model_validate_json(message)
            price = to_ticker_price(tick)
            if price is None:
                return
            price_store.write(price)
            logger.debug("price stored %s ltp=%s", price.symbol, price.ltp)
        except Exception as exc:
            logger.warning("Dropping NSE message due to error: %s", exc)


nse_ws_client = NseWebSocketClient()
