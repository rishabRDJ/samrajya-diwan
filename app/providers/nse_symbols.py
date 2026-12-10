import asyncio
import csv
import io
import logging
import urllib.request
from typing import Dict, Optional

import httpx

from app.providers.nse_indices import (
    DEFAULT_TIMEOUT,
    IndexSnapshot,
    fetch_all_indices,
)

logger = logging.getLogger(__name__)

FYERS_NSE_CM_URL = "https://public.fyers.in/sym_details/NSE_CM.csv"
MAINBOARD_SERIES = ("-EQ", "-BE", "-BZ")


class NSESymbolMapper:
    """Fetches, filters, and provides fast lookups for NSE mainboard equities and indices."""

    def __init__(self, source: str = FYERS_NSE_CM_URL, is_url: bool = True):
        self.source = source
        self.is_url = is_url
        self._instruments: Dict[str, dict] = {}
        self._by_fyers_symbol: Dict[str, dict] = {}
        self._by_isin: Dict[str, dict] = {}

    def load(self) -> Dict[str, dict]:
        """Fetches and parses the Fyers CSV, populating internal lookup indexes."""
        if self.is_url:
            req = urllib.request.Request(self.source, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as response:
                content = response.read().decode("utf-8")
            reader = csv.reader(io.StringIO(content))
            self._parse_rows(reader)
        else:
            with open(self.source, mode="r", encoding="utf-8") as f:
                self._parse_rows(csv.reader(f))

        return self._instruments

    def _parse_rows(self, reader) -> None:
        self._instruments.clear()
        self._by_fyers_symbol.clear()
        self._by_isin.clear()

        for row in reader:
            if len(row) < 14:
                continue

            fytoken = row[0].strip()
            name = row[1].strip()
            instrument_type = row[2].strip()  # 0 = Equity, 2 = ETF, 10 = Index
            lot_size = row[3].strip()
            tick_size = row[4].strip()
            isin = row[5].strip()
            fyers_symbol = row[9].strip()     # e.g., NSE:RELIANCE-EQ or NSE:NIFTY50-INDEX
            exchange = row[10].strip()        # 10 = NSE
            segment = row[11].strip()         # 10 = Capital Market (CM)
            clean_ticker = row[13].strip()    # e.g., RELIANCE or NIFTY50

            if exchange != "10" or segment != "10":
                continue

            is_mainboard_equity = (
                instrument_type == "0"
                and fyers_symbol.endswith(MAINBOARD_SERIES)
                and lot_size == "1"
                and isin.startswith("INE")
            )

            is_index = (
                instrument_type == "10"
                and fyers_symbol.endswith("-INDEX")
            )

            if not (is_mainboard_equity or is_index):
                continue

            record = {
                "symbol": clean_ticker,
                "fyers_symbol": fyers_symbol,
                "fytoken": fytoken,
                "type": "INDEX" if is_index else "EQUITY",
                "isin": isin if is_mainboard_equity else None,
                "name": name,
                "series": fyers_symbol.split("-")[-1],
                "tick_size": float(tick_size),
            }

            self._instruments[clean_ticker] = record
            self._by_fyers_symbol[fyers_symbol] = record
            if is_mainboard_equity:
                self._by_isin[isin] = record

    @property
    def all(self) -> Dict[str, dict]:
        """Returns all mapped instruments keyed by clean ticker."""
        return self._instruments

    @property
    def equities(self) -> Dict[str, dict]:
        """Returns only mainboard NSE equities."""
        return {k: v for k, v in self._instruments.items() if v["type"] == "EQUITY"}

    @property
    def indices(self) -> Dict[str, dict]:
        """Returns only NSE indices."""
        return {k: v for k, v in self._instruments.items() if v["type"] == "INDEX"}

    def get_by_symbol(self, symbol: str) -> Optional[dict]:
        """Lookup by clean NSE symbol (e.g., 'RELIANCE', 'NIFTY50')."""
        return self._instruments.get(symbol.upper())

    def get_by_fyers_symbol(self, fyers_symbol: str) -> Optional[dict]:
        """Lookup by Fyers format (e.g., 'NSE:RELIANCE-EQ')."""
        return self._by_fyers_symbol.get(fyers_symbol.upper())

    def get_by_isin(self, isin: str) -> Optional[dict]:
        """Lookup equity by ISIN (e.g., 'INE002A01018')."""
        return self._by_isin.get(isin.upper())


def load_nse_symbols(source: str = FYERS_NSE_CM_URL, is_url: bool = True) -> NSESymbolMapper:
    """Convenience factory to initialize and load the mapper in one call."""
    mapper = NSESymbolMapper(source=source, is_url=is_url)
    mapper.load()
    return mapper


async def load_market_snapshot() -> dict:
    async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, follow_redirects=True) as client:
        mapper, (indices_results, by_isin) = await asyncio.gather(
            asyncio.to_thread(load_nse_symbols),
            fetch_all_indices(client),
        )

    # Enrich each equity record with `industry` when its ISIN is in the index data.
    equities: list[dict] = []
    for record in mapper.equities.values():
        enriched = dict(record)  # don't mutate the mapper's cached record
        enriched.pop("type", None)  # all rows here are EQUITY; redundant
        hit = by_isin.get(record.get("isin") or "")
        enriched["industry"] = hit["industry"] if hit else None
        equities.append(enriched)

    indices: list[dict] = []
    errors: dict[str, str] = {}
    for slug, result in indices_results.items():
        if isinstance(result, IndexSnapshot):
            # Response shape: {name, fetched_at, isins, symbols} — `source` deliberately omitted.
            indices.append(
                {
                    "name": result.name,
                    "fetched_at": result.fetched_at,
                    "isins": result.isins,
                    "symbols": result.symbols,
                }
            )
        else:
            errors[slug] = f"{type(result).__name__}: {result}"

    out: dict = {"equities": equities, "indices": indices}
    if errors:
        logger.warning("index fetch partial failure: %s", errors)
        out["errors"] = errors
    return out
