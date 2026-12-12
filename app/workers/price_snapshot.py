import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.db import redis as redis_store
from app.services.price_store import price_store
from app.workers.ist_clock import ist_clock_worker

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
TICK_SECONDS = 60
SNAPSHOT_INTERVAL_MIN = 15
REDIS_LTP_KEY = "market:nse:ltp"


async def restore_price_store() -> None:
    """One-shot startup: restore price_store from the last Redis snapshot."""
    try:
        mapping = await redis_store.get_client().hgetall(REDIS_LTP_KEY)
    except Exception as exc:
        logger.warning("Price store restore skipped: %s", exc)
        return
    if not mapping:
        logger.info("No cached prices in %s; starting empty", REDIS_LTP_KEY)
        return
    loaded = price_store.load(mapping)
    logger.info("Restored price store from %s: %d symbols", REDIS_LTP_KEY, loaded)


class PriceSnapshotWorker:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._last_snapshot_minute: tuple[int, int, int, int] | None = None

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="price-snapshot-worker")
        logger.info("Price snapshot worker started")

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
        logger.info("Price snapshot worker stopped")

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception as exc:
                logger.exception("Price snapshot tick failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
                break
            except asyncio.TimeoutError:
                pass

    async def _tick(self) -> None:
        now = datetime.now(IST)
        if now.minute % SNAPSHOT_INTERVAL_MIN != 0:
            return
        bucket = (now.year, now.month, now.day, now.hour * 60 + now.minute)
        if bucket == self._last_snapshot_minute:
            return
        if not ist_clock_worker.market_live:
            return
        if len(price_store) == 0:
            logger.info("Price store empty; skipping snapshot")
            self._last_snapshot_minute = bucket
            return
        await self._snapshot(now)
        self._last_snapshot_minute = bucket

    async def snapshot_now(self, reason: str) -> None:
        """Force a snapshot regardless of market_live or minute alignment."""
        if len(price_store) == 0:
            logger.info("Price store empty; skipping forced snapshot (%s)", reason)
            return
        now = datetime.now(IST)
        logger.info("Forcing price snapshot (%s)", reason)
        await self._snapshot(now)

    async def _snapshot(self, now: datetime) -> None:
        prices = price_store.all()
        mapping = {sym: price.model_dump_json() for sym, price in prices.items()}
        try:
            client = redis_store.get_client()
            await client.hset(REDIS_LTP_KEY, mapping=mapping)
        except Exception as exc:
            logger.warning("Failed to persist price snapshot to Redis: %s", exc)
            return
        logger.info(
            "Redis snapshot stored %s symbols=%d at %s",
            REDIS_LTP_KEY,
            len(mapping),
            now.isoformat(),
        )


price_snapshot_worker = PriceSnapshotWorker()
