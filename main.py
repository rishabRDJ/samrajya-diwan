"""Samrajya Diwan — HTTP service.

Run:
    pip install fastapi uvicorn
    uvicorn main:app --reload --port 3002
"""

from dataclasses import asdict

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response

from app.providers import yahoo

app = FastAPI(title="Samrajya Diwan", version="0.1")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/yahoo/chart/{symbol}")
def yahoo_chart(
    symbol: str,
    range: str = Query("1d"),
    interval: str = Query("5m"),
):
    """OHLCV bars + meta for one symbol.

    Example: /yahoo/chart/AAPL?range=5d&interval=5m
    """
    try:
        ch = yahoo.get_chart(symbol, range=range, interval=interval)
    except yahoo.YahooError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {
        "symbol": ch.symbol,
        "interval": ch.interval,
        "currency": ch.currency,
        "prev_close": ch.prev_close,
        "data_time": ch.data_time,
        "bars": [asdict(b) for b in ch.bars],
    }


@app.get("/yahoo/quote/{symbol}")
def yahoo_quote(symbol: str):
    """Latest quote for one symbol.

    Example: /yahoo/quote/TSLA
    """
    try:
        return asdict(yahoo.get_quote(symbol))
    except yahoo.YahooError as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/yahoo/quotes")
def yahoo_quotes(symbols: str = Query(..., description="comma-separated tickers")):
    """Batched quotes (<=20 per upstream call).

    Example: /yahoo/quotes?symbols=AAPL,MSFT,RELIANCE.NS
    """
    syms = [s for s in (x.strip() for x in symbols.split(",")) if s]
    if not syms:
        raise HTTPException(status_code=400, detail="no symbols given")
    try:
        quotes = yahoo.get_quotes(syms)
    except yahoo.YahooError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return [asdict(q) for q in quotes]


@app.get("/yahoo/news/{symbol}")
def yahoo_news(symbol: str):
    """Raw RSS 2.0 feed for a symbol.

    Example: /yahoo/news/AAPL
    """
    try:
        raw = yahoo.get_news_rss(symbol)
    except yahoo.YahooError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return Response(content=raw, media_type="application/rss+xml")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=3002, reload=True)
