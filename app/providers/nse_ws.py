"""NSE indices WebSocket client managed by the FastAPI lifespan."""

import asyncio
import logging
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


def _build_url(index: str) -> str:
    return f"{NSE_WS_HOST}/streams/indices/high/{quote(index)}"


class NseWebSocketClient:
    def __init__(self, index: str = DEFAULT_INDEX) -> None:
        self._index = index
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None:
            return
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
        while not self._stop.is_set():
            try:
                async with websockets.connect(
                    url,
                    additional_headers=headers,
                    ping_interval=None,
                    max_size=None,
                ) as ws:
                    logger.info("Connected to NSE stream %s", self._index)
                    async for message in ws:
                        await self._handle_message(message)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("NSE WebSocket error: %s", exc)
            if self._stop.is_set():
                break
            try:
                await asyncio.wait_for(
                    self._stop.wait(), timeout=RECONNECT_DELAY_SECONDS
                )
            except asyncio.TimeoutError:
                pass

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
