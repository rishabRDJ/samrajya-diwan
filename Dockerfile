# Production image for diwan. Same shape as the dwarpal prod image:
#   wait for infra → run migrations → start the server (no hot-reload).
#
# Build locally:   docker build -t samrajya-diwan .
# Run locally:     docker run --env-file .env -p 3002:3002 samrajya-diwan

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app

# netcat for the DB wait-loop at startup.
RUN apt-get update \
    && apt-get install -y --no-install-recommends netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# Prefer pyproject.toml / requirements.txt when they exist; otherwise fall
# back to the explicit dep list the dev image uses. asyncpg replaces aiomysql
# now that the Samrajya stack runs on Postgres.
RUN if [ -f pyproject.toml ]; then uv sync --no-dev; \
    elif [ -f requirements.txt ]; then uv venv && uv pip install -r requirements.txt; \
    else uv venv && uv pip install fastapi "uvicorn[standard]" httpx pydantic pydantic-settings motor redis sqlalchemy asyncpg alembic; fi

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:${PATH}"

EXPOSE 3002

# Wait for mongo and redis, apply alembic migrations if configured, then
# boot uvicorn without --reload.
CMD ["sh", "-c", "\
    MONGO_HOST=$(uv run python -c \"from urllib.parse import urlparse; u=urlparse('$MONGO_URI'); print(u.hostname)\"); \
    MONGO_PORT=$(uv run python -c \"from urllib.parse import urlparse; u=urlparse('$MONGO_URI'); print(u.port or 27017)\"); \
    REDIS_HOST=$(uv run python -c \"from urllib.parse import urlparse; u=urlparse('$REDIS_URL'); print(u.hostname)\"); \
    REDIS_PORT=$(uv run python -c \"from urllib.parse import urlparse; u=urlparse('$REDIS_URL'); print(u.port or 6379)\"); \
    until nc -z \"$DB_HOST\" \"$DB_PORT\"; do echo \"waiting for postgres $DB_HOST:$DB_PORT...\"; sleep 2; done; \
    until nc -z \"$MONGO_HOST\" \"$MONGO_PORT\"; do echo \"waiting for mongo $MONGO_HOST:$MONGO_PORT...\"; sleep 2; done; \
    until nc -z \"$REDIS_HOST\" \"$REDIS_PORT\"; do echo \"waiting for redis $REDIS_HOST:$REDIS_PORT...\"; sleep 2; done; \
    echo 'infra is up, running migrations'; \
    if [ -f alembic.ini ]; then uv run alembic upgrade head; else echo 'no alembic.ini yet, skipping migrations'; fi; \
    uv run uvicorn diwan.main:app --host 0.0.0.0 --port 3002"]
