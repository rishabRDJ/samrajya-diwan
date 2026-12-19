import json

from fastapi import APIRouter, HTTPException, Query

from diwan.db import redis as redis_store
from diwan.workers.ist_clock import ist_clock_worker

router = APIRouter(prefix="/dev", tags=["dev"])


@router.get("/ist-time")
def ist_time() -> dict:
    """Return the last IST tick recorded by the worker."""
    return ist_clock_worker.snapshot()


@router.get("/redis/keys")
async def redis_keys(pattern: str = Query("*", description="Glob, e.g. market:*")) -> dict:
    """List Redis keys matching a glob pattern (default: all keys)."""
    client = redis_store.get_client()
    keys: list[str] = []
    async for key in client.scan_iter(match=pattern):
        keys.append(key)
    keys.sort()
    return {"pattern": pattern, "count": len(keys), "keys": keys}


@router.get("/redis/value")
async def redis_value(key: str = Query(..., description="Exact Redis key")) -> dict:
    """Return the value stored at `key`, with its Redis type."""
    client = redis_store.get_client()
    key_type = await client.type(key)
    if key_type == "none":
        raise HTTPException(status_code=404, detail=f"key not found: {key}")

    if key_type == "string":
        raw = await client.get(key)
        value = _try_json(raw)
    elif key_type == "hash":
        raw = await client.hgetall(key)
        value = {field: _try_json(v) for field, v in raw.items()}
    elif key_type == "list":
        raw = await client.lrange(key, 0, -1)
        value = [_try_json(v) for v in raw]
    elif key_type == "set":
        raw = await client.smembers(key)
        value = sorted(_try_json(v) for v in raw)
    elif key_type == "zset":
        raw = await client.zrange(key, 0, -1, withscores=True)
        value = [{"member": _try_json(m), "score": s} for m, s in raw]
    else:
        value = f"<unsupported type: {key_type}>"

    return {"key": key, "type": key_type, "value": value}


def _try_json(raw):
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw
