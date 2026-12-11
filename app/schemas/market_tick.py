"""Pydantic models for the NSE indices WebSocket tick payload."""

from pydantic import BaseModel, ConfigDict


class OrderBook(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    buyOrderPrice1: float | None = None
    buyOrderQty1: int | None = None
    buyOrderPrice2: float | None = None
    buyOrderQty2: int | None = None
    buyOrderPrice3: float | None = None
    buyOrderQty3: int | None = None
    buyOrderPrice4: float | None = None
    buyOrderQty4: int | None = None
    buyOrderPrice5: float | None = None
    buyOrderQty5: int | None = None

    sellOrderPrice1: float | None = None
    sellOrderQty1: int | None = None
    sellOrderPrice2: float | None = None
    sellOrderQty2: int | None = None
    sellOrderPrice3: float | None = None
    sellOrderQty3: int | None = None
    sellOrderPrice4: float | None = None
    sellOrderQty4: int | None = None
    sellOrderPrice5: float | None = None
    sellOrderQty5: int | None = None

    totalBuyQty: int | None = None
    totalSellQty: int | None = None
    percentBuy: float | None = None
    percentSell: float | None = None


class MarketTick(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    symbol: str
    series: str | None = None
    ltp: float | None = None
    change: float | None = None
    open: float | None = None
    low: float | None = None
    high: float | None = None
    close: float | None = None
    volume: int | None = None
    value: float | None = None
    timestamp: str | None = None
    dessiminationTime: str | None = None

    indStatus: str | None = None
    mktStatus: str | None = None
    indVal: float | None = None
    index: str | None = None
    indexName: str | None = None

    ieq: float | None = None
    iep: float | None = None
    iiq: float | None = None
    atMarketOrder: float | None = None

    spoChange: float | None = None
    spoPchange: float | None = None
    spos: bool | None = None

    pchange: float | None = None
    ichange: float | None = None
    iperChange: float | None = None

    orderBook: OrderBook | None = None


class TickerPrice(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: str
    ltp: float
    change: float | None = None
    pchange: float | None = None
    volume: int | None = None
    t: int
