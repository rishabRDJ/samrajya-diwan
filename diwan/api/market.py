import logging

from fastapi import APIRouter, HTTPException

from diwan.db import redis as redis_store
from diwan.providers.nse_indices import utc_now_z
from diwan.providers.nse_symbols import load_market_snapshot

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/market", tags=["market"])

KEY_EQUITIES = "market:nse:equities"
KEY_INDICES = "market:nse:indices"
KEY_META = "market:nse:meta"


def _shape_indices(indices: list[dict]) -> list[dict]:
    """Add `id` and `count`; preserve name/fetched_at/isins/symbols."""
    return [
        {
            "id": idx["name"].replace(" ", "_"),
            "name": idx["name"],
            "count": len(idx["isins"]),
            "fetched_at": idx["fetched_at"],
            "isins": idx["isins"],
            "symbols": idx["symbols"],
        }
        for idx in indices
    ]


@router.get("/refresh")
async def refresh():
    """Fetch live, enrich, write to Redis, return a summary."""
    try:
        snapshot = await load_market_snapshot()
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"failed to load market snapshot: {exc}"
        ) from exc

    equities = snapshot["equities"]
    indices = _shape_indices(snapshot["indices"])
    errors: dict = snapshot.get("errors", {})
    meta = {"version": utc_now_z(), "total_equities": len(equities)}

    # Log+continue on Redis failure; surface in errors so the caller sees it.
    try:
        await redis_store.set_json(KEY_EQUITIES, equities)
        await redis_store.set_json(KEY_INDICES, indices)
        await redis_store.set_json(KEY_META, meta)
    except Exception as exc:
        logger.error("redis write failed", extra={"error": str(exc)})
        errors["redis"] = f"{type(exc).__name__}: {exc}"

    return {
        "meta": meta,
        "equity_count": len(equities),
        "index_count": len(indices),
        "errors": errors or None,
    }


@router.get("/nse/symbols")
async def nse_symbols():
    """Return the latest snapshot from Redis. 404 if /market/refresh has not run yet."""
    equities = await redis_store.get_json(KEY_EQUITIES)
    indices = await redis_store.get_json(KEY_INDICES)
    meta = await redis_store.get_json(KEY_META)

    if equities is None or indices is None or meta is None:
        raise HTTPException(
            status_code=404,
            detail="no snapshot in Redis; call /market/refresh first",
        )

    return {"meta": meta, "equities": equities, "indices": indices}
