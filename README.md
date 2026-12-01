# Samrajya: Diwan (Trading Engine)

## Overview

Diwan is the trading engine of Project Samrajya. During market hours (9:15 AM to 3:30 PM IST) it holds a WebSocket connection to the Fyers API, turns live ticks into 1-minute and 5-minute candles, detects Smart Money Concepts setups (displacement, Order Blocks, Fair Value Gaps) and runs a paper-trading ledger. Backtests run the same strategy code on historical candles, so backtest and live results describe the same logic.

Diwan never places real orders in Phase 1, and it never handles user login: it fetches the daily Fyers access token from Dwarpal.

## Tech Stack

- Language: Python 3.15 (pinned in `.python-version`; fall back to 3.14 if a dependency has no 3.15 build)
- Package and environment manager: uv
- Web framework: FastAPI, served by Uvicorn
- Validation and settings: Pydantic
- Database: MongoDB Atlas (M0 free tier), async driver `motor`
- Events: Upstash Redis Streams (`trade.closed`)
- Market data: `fyers-apiv3` Python SDK (Data Socket; TBT socket for 50-level depth)
- Lint and format: ruff
- Tests: pytest
- Backtest analysis: pandas, loaded only by the backtest entry point

## Core Responsibilities

1. Fetch the Fyers access token from Dwarpal at boot (system credential).
2. Ingest the Fyers Data Socket (Tier 1) and, for top candidates, the TBT depth socket (Tier 2).
3. Aggregate ticks into 1-minute and 5-minute candles in memory and write them to MongoDB in batches when each candle closes.
4. Rank the universe by momentum (top gainers and losers) on a timer.
5. Detect displacement, Order Blocks and Fair Value Gaps with pure, unit-tested functions.
6. Open and close paper trades and keep the paper ledger.
7. Append a `trade.closed` event, with the trade's rationale, to a Redis Stream for Mantri.
8. Serve REST endpoints for Darbar: trades, active zones, paper balance, halt and start.

## Project Structure

```text
samrajya-diwan/
├── .venv/                    # Virtual environment, created by uv (never committed)
├── .python-version           # Python version for this project
├── pyproject.toml            # Project metadata and dependencies (replaces requirements.txt)
├── uv.lock                   # Exact resolved versions (committed)
├── .env.example              # Variable names with placeholder values
├── .gitignore
├── src/
│   └── diwan/                # Main application package
│       ├── __init__.py
│       ├── main.py           # Entry point: FastAPI app (uvicorn diwan.main:app)
│       ├── config.py         # Settings from environment variables, validated at boot
│       ├── logging_config.py # JSON logs in the same shape as Dwarpal (pino)
│       ├── auth/             # Fetches the Fyers token from Dwarpal
│       │   ├── __init__.py
│       │   └── dwarpal_client.py
│       ├── market_data/      # Fyers sockets, candles, momentum ranking, depth
│       │   ├── __init__.py
│       │   ├── feed.py
│       │   ├── candles.py
│       │   └── ranking.py
│       ├── strategy/         # Pure SMC functions, shared by live trading and backtests
│       │   ├── __init__.py
│       │   └── order_block.py
│       ├── paper_trading/    # Paper orders, positions and ledger
│       │   ├── __init__.py
│       │   └── service.py
│       ├── events/           # trade.closed producer (Redis Streams)
│       │   ├── __init__.py
│       │   └── publisher.py
│       ├── api/              # REST routes for Darbar
│       │   ├── __init__.py
│       │   └── routes.py
│       ├── shared/           # Data models and utilities used by several features
│       │   ├── __init__.py
│       │   └── models.py
│       └── backtest/         # python -m diwan.backtest
│           ├── __init__.py
│           └── __main__.py
└── tests/
    ├── test_order_block.py
    └── test_candles.py
```

Conventions:

- Package and module names are lowercase with underscores (`paper_trading`, not `paperTrading`). Python imports use these names directly, and ruff's naming rules expect them.
- Each feature folder is a package with its own `__init__.py`. Code shared by several features goes in `shared/`.
- `strategy/` does no I/O (no network, database or clock calls), so the same functions run in live trading and in backtests.

## Environment Variables

Copy `.env.example` to `.env` and fill in real values. Never commit `.env`.

```env
APP_ENV=local                          # local | preview | production
LOG_LEVEL=info
PORT=3002

DWARPAL_API_URL=http://localhost:3000  # Fetches the Fyers access token
DWARPAL_SYSTEM_TOKEN=change-me         # Diwan's system credential for /internal/fyers-token

FYERS_APP_ID=XXXXXXXX-100              # Data Socket needs App ID + access token; the secret stays in Dwarpal

MONGO_URI=mongodb+srv://user:pass@cluster.mongodb.net/diwan
REDIS_URL=rediss://default:pass@upstash-host:port
TRADE_CLOSED_STREAM=trade.closed

WATCHLIST=NSE:RELIANCE-EQ,NSE:HDFCBANK-EQ,NSE:INFY-EQ   # Phase 1.1 MVP symbols
```

## Run Locally

Prerequisites: [uv](https://docs.astral.sh/uv/) installed, and Dwarpal running locally.

```bash
uv sync                                   # Create .venv and install exact versions from uv.lock
cp .env.example .env                      # Then edit .env

uv run uvicorn diwan.main:app --reload --port 3002 --env-file .env --no-access-log
```

Readable logs during local development (Diwan's JSON logs use the same format as Dwarpal's):

```bash
uv run uvicorn diwan.main:app --reload --port 3002 --env-file .env --no-access-log | npx pino-pretty
```

## Development

```bash
uv add <package>          # Add a runtime dependency
uv add --dev <package>    # Add a development dependency
uv run pytest             # Run tests
uv run ruff check .       # Lint
uv run ruff format .      # Format
```

## Backtesting (planned)

```bash
uv run python -m diwan.backtest --in data/candles.parquet --config strategy.json --out trades.parquet
```

The backtest imports the same `strategy` module as live trading. Results are analysed with pandas.
