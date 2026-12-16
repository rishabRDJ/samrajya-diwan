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
    until nc -z \"$MONGO_HOST\" \"$MONGO_PORT\"; do echo \"waiting for mongo $MONGO_HOST:$MONGO_PORT...\"; sleep 2; done; \
    until nc -z \"$REDIS_HOST\" \"$REDIS_PORT\"; do echo \"waiting for redis $REDIS_HOST:$REDIS_PORT...\"; sleep 2; done; \
    echo 'infra is up, running migrations'; \
    if [ -f alembic.ini ]; then uv run alembic upgrade head; else echo 'no alembic.ini yet, skipping migrations'; fi; \
    if [ -f pyproject.toml ]; then uv run uvicorn diwan.main:app --host 0.0.0.0 --port 3002; \
    else uv run uvicorn main:app --host 0.0.0.0 --port 3002; fi"]
