from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import market
from app.db.redis import close_redis, init_redis


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_redis()
    yield
    await close_redis()


app = FastAPI(title="Samrajya Diwan", version="0.1", lifespan=lifespan)
app.include_router(market.router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=3002, reload=True)
