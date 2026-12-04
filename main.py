"""Samrajya Diwan — HTTP service.

Run:
    pip install fastapi uvicorn
    uvicorn main:app --reload --port 3002
"""

from dataclasses import asdict

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response

from app.api import market

app = FastAPI(title="Samrajya Diwan", version="0.1")
app.include_router(market.router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=3002, reload=True)
