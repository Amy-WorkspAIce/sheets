"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AMY_", env_file=".env", extra="ignore")

    # Where workbooks live (SQLite) and secrets. Map to a volume.
    data_dir: Path = Path("/data")

    # Sheets' own API key: for its web UI, its API and its MCP endpoint. Auto-generated into
    # data_dir if unset (the hub sets it).
    api_key: str | None = None
    # From the hub (identity_env): signs people in with their hub account (ADR-0017).
    hub_secret: str | None = None

    # The AI Platform, for AI features inside the grid (optional). The hub passes these in.
    ai_url: str | None = None
    ai_key: str | None = None

    # Deleted workbooks stay in the trash this long.
    trash_days: int = 30

    # Directory holding the built frontend. Served at / when present.
    static_dir: Path = Path("/app/static")


@lru_cache
def get_settings() -> Settings:
    return Settings()
