"""Daily worker: runs /market/refresh at 00:00 UTC."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.api import market

logger = logging.getLogger(__name__)

REFRESH_HOUR_UTC = 0
REFRESH_MINUTE_UTC = 0


def _seconds_until_next_run(now: datetime) -> float:
    target = now.replace(
        hour=REFRESH_HOUR_UTC, minute=REFRESH_MINUTE_UTC, second=0, microsecond=0
    )
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


class MarketRefreshWorker:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="market-refresh-worker")
        logger.info("Market refresh worker started (daily at 00:00 UTC)")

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
        logger.info("Market refresh worker stopped")

    async def _run(self) -> None:
        while not self._stop.is_set():
            delay = _seconds_until_next_run(datetime.now(timezone.utc))
            logger.info("Next market refresh in %.0fs", delay)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
                break
            except asyncio.TimeoutError:
                pass
            try:
                result = await market.refresh()
                logger.info(
                    "Daily market refresh complete: equities=%s indices=%s",
                    result.get("equity_count"),
                    result.get("index_count"),
                )
            except Exception as exc:
                logger.exception("Daily market refresh failed: %s", exc)


market_refresh_worker = MarketRefreshWorker()
