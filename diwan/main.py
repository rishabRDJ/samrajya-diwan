from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from diwan.api import dev, market, stocks
from diwan.config import settings
from diwan.db.redis import close_redis, init_redis
from diwan.workers.ist_clock import ist_clock_worker
from diwan.workers.market_refresh import market_refresh_worker
from diwan.workers.price_snapshot import price_snapshot_worker, restore_price_store


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_redis()
    await restore_price_store()
    await ist_clock_worker.start()
    await price_snapshot_worker.start()
    await market_refresh_worker.start()
    try:
        yield
    finally:
        await market_refresh_worker.stop()
        try:
            await price_snapshot_worker.snapshot_now("shutdown")
        except Exception:
            pass
        await price_snapshot_worker.stop()
        await ist_clock_worker.stop()
        await close_redis()


app = FastAPI(title="Samrajya Diwan", version="0.1", lifespan=lifespan)


def _split_cors(origins: list[str]) -> tuple[list[str], str | None]:
    """Split CORS_ORIGINS into exact origins and a combined /regex/ pattern."""
    exact: list[str] = []
    regexes: list[str] = []
    for o in origins:
        if o.startswith("/") and o.endswith("/") and len(o) > 2:
            regexes.append(o[1:-1])
        else:
            exact.append(o)
    pattern = "|".join(f"(?:{r})" for r in regexes) if regexes else None
    return exact, pattern


_cors_exact, _cors_regex = _split_cors(settings.cors_origins)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_exact,
    allow_origin_regex=_cors_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(market.router)
if settings.app_env == "local":
    app.include_router(dev.router)
app.include_router(stocks.router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=3002, reload=True)
