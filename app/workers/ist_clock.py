"""Background worker that reports IST time and weekday status every minute."""

import asyncio
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
TICK_SECONDS = 60


def check_ist() -> tuple[bool, datetime | None]:
    """Return (is_weekday, ist_time_if_weekday_else_None)."""
    now_ist = datetime.now(IST)
    is_weekday = now_ist.weekday() < 5
    return (True, now_ist) if is_weekday else (False, None)


class IstClockWorker:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.last_is_weekday: bool | None = None
        self.last_ist_time: datetime | None = None
        self.last_checked_at: datetime | None = None

    def snapshot(self) -> dict:
        return {
            "is_weekday": self.last_is_weekday,
            "ist_time": self.last_ist_time.isoformat()
            if self.last_ist_time
            else None,
            "last_checked_at": self.last_checked_at.isoformat()
            if self.last_checked_at
            else None,
        }

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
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
        logger.info("IST clock worker stopped")

    async def _run(self) -> None:
        while not self._stop.is_set():
            is_weekday, ist_time = check_ist()
            self.last_is_weekday = is_weekday
            self.last_ist_time = ist_time
            self.last_checked_at = datetime.now(IST)
            if is_weekday:
                logger.info("Weekday tick: True, IST=%s", ist_time.isoformat())
            else:
                logger.info("Weekday tick: False")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
            except asyncio.TimeoutError:
                pass


ist_clock_worker = IstClockWorker()
