from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator  # type: ignore
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict  # type: ignore


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,  # DB_HOST in .env -> settings.db_host
        extra="ignore",  # unknown .env keys don't crash the app
    )

    # --- App ---
    app_env: str = "local"
    log_level: str = "info"
    port: int = 3002

    # --- Postgres ---
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str

    # --- MongoDB (URL only; driver parses the rest) ---
    mongo_uri: str

    # --- Redis (URL only) ---
    redis_url: str

    # --- Dwarpal ---
    dwarpal_api_url: str
    system_api_key: str

    # --- Darbar / CORS ---
    darbar_app_url: str
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Fyers ---
    fyers_app_id: str

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, v):
        # .env stores these as "a,b,c"; turn them into a real list.
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v


@lru_cache
def get_settings() -> Settings:
    """Cached accessor. Call this from anywhere; it reads .env only once."""
    return Settings()


# Convenience: `from diwan.config import settings`
settings = get_settings()
