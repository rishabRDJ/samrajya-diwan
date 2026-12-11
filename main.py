from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import dev, market, stocks
from app.db.redis import close_redis, init_redis
from app.workers.ist_clock import ist_clock_worker
from app.workers.market_refresh import market_refresh_worker
from app.workers.price_snapshot import price_snapshot_worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_redis()
    await ist_clock_worker.start()
    await price_snapshot_worker.start()
    await market_refresh_worker.start()
    try:
        yield
    finally:
        await market_refresh_worker.stop()
        await price_snapshot_worker.stop()
        await ist_clock_worker.stop()
        await close_redis()

app = FastAPI(title="Samrajya Diwan", version="0.1", lifespan=lifespan)
app.include_router(market.router)
app.include_router(dev.router)
app.include_router(stocks.router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=3002, reload=True)
