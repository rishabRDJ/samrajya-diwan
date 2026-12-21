"""NSE market status API client."""

import logging

import httpx

logger = logging.getLogger(__name__)

NSE_STATUS_URL = "https://www.nseindia.in/api/marketStatus"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
    "Referer": "https://www.nseindia.com/",
}
TIMEOUT_SECONDS = 10
CAPITAL_MARKET = "Capital Market"


async def fetch_market_live() -> bool:
    """Return True if NSE reports Capital Market as Open. Raises on failure."""
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, headers=HEADERS) as client:
        resp = await client.get(NSE_STATUS_URL)
        resp.raise_for_status()
        data = resp.json()
    for entry in data.get("marketState", []):
        if entry.get("market") == CAPITAL_MARKET:
            return str(entry.get("marketStatus", "")).lower() == "open"
    return False
