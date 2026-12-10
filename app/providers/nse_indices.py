import asyncio
import csv
import io
import logging
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://www.niftyindices.com/IndexConstituent"

# NSE sites often refuse requests that do not look like a browser.
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/csv,text/plain,*/*",
}
DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=10.0)

# Indian ISIN: "IN", 9 alphanumerics, 1 check digit.
ISIN_RE = re.compile(r"^IN[A-Z0-9]{9}[0-9]$")

# Status codes worth retrying (temporary). 403 is not retried: it means blocked.
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 1.0

# Column order of the niftyindices constituents CSV.
EXPECTED_HEADER = ("Company Name", "Industry", "Symbol", "Series", "ISIN Code")


class IndexFetchError(Exception):
    """Download failed: blocked, non-retryable status, or retries exhausted."""


class CorruptIndexData(Exception):
    """File downloaded but its content cannot be trusted; keep the last good snapshot."""


@dataclass(frozen=True)
class IndexConfig:
    slug: str          # used in the Redis key, e.g. "nifty50"
    name: str          # display name, e.g. "NIFTY 50"
    url: str           # constituents CSV
    min_members: int   # sanity floor; fewer rows means a broken or partial download (min 1)


INDICES: tuple[IndexConfig, ...] = (
    IndexConfig("nifty50", "NIFTY 50", f"{BASE_URL}/ind_nifty50list.csv", 45),
    IndexConfig("nifty100", "NIFTY 100", f"{BASE_URL}/ind_nifty100list.csv", 90),
    IndexConfig("nifty500", "NIFTY 500", f"{BASE_URL}/ind_nifty500list.csv", 450),
    IndexConfig("niftybank", "NIFTY BANK", f"{BASE_URL}/ind_niftybanklist.csv", 10),
)


@dataclass(frozen=True)
class IndexMember:
    isin: str
    symbol: str
    series: str
    name: str
    industry: str


@dataclass(frozen=True)
class IndexSnapshot:
    name: str
    fetched_at: str    # UTC, "YYYY-MM-DDTHH:MM:SSZ"
    source: str
    members: tuple[IndexMember, ...]

    @property
    def isins(self) -> list[str]:
        return [m.isin for m in self.members]

    @property
    def symbols(self) -> list[str]:
        return [m.symbol for m in self.members]

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "fetched_at": self.fetched_at,
            "source": self.source,
            "isins": self.isins,
            "symbols": self.symbols,
        }


def utc_now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _download(client: httpx.AsyncClient, url: str) -> str:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = await client.get(url, headers=DEFAULT_HEADERS, timeout=DEFAULT_TIMEOUT)
        except httpx.TransportError as exc:  # includes timeouts
            reason = type(exc).__name__
        else:
            if resp.status_code == 200:
                # utf-8-sig strips a BOM that would otherwise corrupt "Company Name".
                return resp.content.decode("utf-8-sig")
            if resp.status_code not in RETRYABLE_STATUS:
                raise IndexFetchError(f"{url} returned HTTP {resp.status_code}")
            reason = f"HTTP {resp.status_code}"

        if attempt == MAX_ATTEMPTS:
            raise IndexFetchError(f"{url} failed after {MAX_ATTEMPTS} attempts: {reason}")

        delay = BACKOFF_BASE_SECONDS * 2 ** (attempt - 1) + random.uniform(0, 0.5)
        logger.warning(
            "index download retry",
            extra={"url": url, "attempt": attempt, "reason": reason, "delay_s": round(delay, 2)},
        )
        await asyncio.sleep(delay)

    raise AssertionError("unreachable")


def _parse(cfg: IndexConfig, text: str) -> tuple[IndexMember, ...]:
    reader = csv.reader(io.StringIO(text, newline=""))

    header = next(reader, None)
    if header is None or tuple(h.strip() for h in header) != EXPECTED_HEADER:
        # Also catches an HTML block/error page served with HTTP 200.
        raise CorruptIndexData(f"{cfg.slug}: unexpected header {header!r}")

    members: list[IndexMember] = []
    seen: set[str] = set()

    for line_no, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue  # blank trailing line

        if len(row) != len(EXPECTED_HEADER):
            raise CorruptIndexData(f"{cfg.slug}: line {line_no} has {len(row)} columns")

        name, industry, symbol, series, isin = (cell.strip() for cell in row)

        if not all((name, industry, symbol, series)):
            raise CorruptIndexData(f"{cfg.slug}: line {line_no} has an empty field")
        if not ISIN_RE.match(isin):
            raise CorruptIndexData(f"{cfg.slug}: line {line_no} invalid ISIN {isin!r}")
        if isin in seen:
            raise CorruptIndexData(f"{cfg.slug}: line {line_no} duplicate ISIN {isin}")

        seen.add(isin)
        members.append(
            IndexMember(isin=isin, symbol=symbol, series=series, name=name, industry=industry)
        )

    floor = max(cfg.min_members, 1)  # an empty file is never valid
    if len(members) < floor:
        raise CorruptIndexData(f"{cfg.slug}: {len(members)} members, expected at least {floor}")

    return tuple(members)


async def fetch_index(client: httpx.AsyncClient, cfg: IndexConfig) -> IndexSnapshot:
    text = await _download(client, cfg.url)
    fetched_at = utc_now_z()
    members = _parse(cfg, text)
    logger.info("index fetched", extra={"index": cfg.slug, "members": len(members)})
    return IndexSnapshot(name=cfg.name, fetched_at=fetched_at, source=cfg.url, members=members)


async def fetch_all_indices(
    client: httpx.AsyncClient,
    indices: tuple[IndexConfig, ...] = INDICES,
) -> tuple[dict[str, IndexSnapshot | Exception], dict[str, dict]]:
    results = await asyncio.gather(
        *(fetch_index(client, cfg) for cfg in indices),
        return_exceptions=True,
    )

    snapshots: dict[str, IndexSnapshot | Exception] = {}
    by_isin: dict[str, dict] = {}
    for cfg, result in zip(indices, results):
        if isinstance(result, BaseException) and not isinstance(result, Exception):
            raise result  # cancellation / KeyboardInterrupt must propagate
        if isinstance(result, Exception):
            logger.error(
                "index fetch failed",
                extra={"index": cfg.slug, "error": type(result).__name__, "detail": str(result)},
            )
            snapshots[cfg.slug] = result
            continue

        snapshots[cfg.slug] = result
        for m in result.members:
            by_isin.setdefault(
                m.isin,
                {
                    "symbol": m.symbol,
                    "isin": m.isin,
                    "series": m.series,
                    "industry": m.industry,
                },
            )
    return snapshots, by_isin