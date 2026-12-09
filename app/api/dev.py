from fastapi import APIRouter

from app.workers.ist_clock import ist_clock_worker

router = APIRouter(prefix="/dev", tags=["dev"])

@router.get("/ist-time")
def ist_time() -> dict:
    """Return the last IST tick recorded by the worker."""
    return ist_clock_worker.snapshot()
