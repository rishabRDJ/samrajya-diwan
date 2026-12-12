"""Per-minute worker: tracks IST time, market-live state, and NSE WS lifecycle."""

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

from app.db import redis as redis_store
from app.providers.nse_status import fetch_market_live
from app.providers.nse_ws import nse_ws_client

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
TICK_SECONDS = 60
STATUS_CHECK_INTERVAL_OPEN_MIN = 5
STATUS_CHECK_INTERVAL_CLOSED_MIN = 15
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
REDIS_STATUS_KEY = "market:nse:status"


def _ist_now() -> datetime:
    return datetime.now(IST)


def _in_trading_window(now: datetime) -> bool:
    return (
        now.weekday() < 5
        and MARKET_OPEN <= now.time() <= MARKET_CLOSE
    )


class IstClockWorker:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.last_ist_time: datetime | None = None
        self.market_live: bool = False
        self.nse_connection: bool = False
        self.last_status_source: str | None = None
        self.last_status_error: str | None = None
        self.last_status_checked_at: datetime | None = None

    def snapshot(self) -> dict:
        return {
            "ist_time": self.last_ist_time.isoformat() if self.last_ist_time else None,
            "market_live": self.market_live,
            "nse_connection": self.nse_connection,
            "last_status_source": self.last_status_source,
            "last_status_error": self.last_status_error,
            "last_status_checked_at": self.last_status_checked_at.isoformat()
            if self.last_status_checked_at
            else None,
        }

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        await self._seed_from_redis()
        self._task = asyncio.create_task(self._run(), name="ist-clock-worker")
        logger.info("IST clock worker started")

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
        if self.nse_connection:
            await nse_ws_client.stop()
            self.nse_connection = False
        logger.info("IST clock worker stopped")

    async def _seed_from_redis(self) -> None:
        try:
            cached = await redis_store.get_json(REDIS_STATUS_KEY)
        except Exception as exc:
            logger.warning("Failed to read cached market status: %s", exc)
            cached = None
        if cached is not None:
            self.market_live = bool(cached.get("market_live"))
            self.last_status_source = "cache"
            logger.info("Seeded market_live=%s from Redis", self.market_live)

    async def _run(self) -> None:
        await self._check_status(force=True)
        await self._reconcile_connection()
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
                break
            except asyncio.TimeoutError:
                pass
            await self._tick()

    async def _tick(self) -> None:
        now = _ist_now()
        self.last_ist_time = now
        interval = (
            STATUS_CHECK_INTERVAL_OPEN_MIN
            if self.market_live
            else STATUS_CHECK_INTERVAL_CLOSED_MIN
        )
        if now.minute % interval == 0:
            await self._check_status()
        await self._reconcile_connection()

    async def _check_status(self, force: bool = False) -> None:
        now = _ist_now()
        try:
            live = await fetch_market_live()
        except Exception as exc:
            logger.warning("NSE marketStatus check failed: %s", exc)
            self.last_status_error = str(exc)
            if self.last_status_source is None:
                self.market_live = _in_trading_window(now)
                self.last_status_source = "fallback"
                logger.info(
                    "No cached status; using time-window fallback market_live=%s",
                    self.market_live,
                )
            return
        previous = self.market_live
        self.market_live = live
        self.last_status_source = "api"
        self.last_status_error = None
        self.last_status_checked_at = now
        try:
            await redis_store.set_json(
                REDIS_STATUS_KEY,
                {
                    "market_live": live,
                    "checked_at": now.isoformat(),
                    "source": "api",
                },
            )
            logger.info(
                "Redis snapshot stored %s=market_live=%s", REDIS_STATUS_KEY, live
            )
        except Exception as exc:
            logger.warning("Failed to persist market status to Redis: %s", exc)
        if previous != live:
            logger.info("marketLive transition %s -> %s", previous, live)
            if previous and not live:
                from app.workers.price_snapshot import price_snapshot_worker

                try:
                    await price_snapshot_worker.snapshot_now("market_live true->false")
                except Exception as exc:
                    logger.warning("Close-time snapshot failed: %s", exc)

    async def _reconcile_connection(self) -> None:
        if self.market_live and not self.nse_connection:
            if self.last_status_source == "fallback":
                return
            try:
                await nse_ws_client.start()
                self.nse_connection = True
                logger.info("NSE WS connected (market_live=True)")
            except Exception as exc:
                logger.warning("Failed to start NSE WS: %s", exc)
        elif not self.market_live and self.nse_connection:
            if self.last_status_source != "api":
                return
            try:
                await nse_ws_client.stop()
            finally:
                self.nse_connection = False
                logger.info("NSE WS disconnected (market_live=False)")


ist_clock_worker = IstClockWorker()
