"""Application settings, loaded from environment / .env."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", Path(".env")),
        env_prefix="PW_",
        extra="ignore",
    )

    # --- storage ---------------------------------------------------------
    # SQLite by default (zero-ops, plenty for single-user scale). Swap to
    # postgresql+asyncpg://... and install the `postgres` extra for a server DB.
    database_url: str = f"sqlite+aiosqlite:///{DATA_DIR / 'pricewatch.db'}"
    data_dir: Path = DATA_DIR

    # --- api -------------------------------------------------------------
    # Bind locally by default; opt in to LAN exposure with PW_API_HOST=0.0.0.0.
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    # Single-user bearer token. Generated into .env on first `pricewatch init`.
    api_token: str = "change-me"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # --- scraping --------------------------------------------------------
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    default_rate_limit_rps: float = 0.2  # 1 request / 5s per domain
    max_concurrent_domains: int = 3
    http_cache_ttl_seconds: int = 3600
    http_timeout_seconds: float = 30.0
    max_retries: int = 3
    # Auto-disable a source after this many consecutive blocked runs.
    block_cooldown_threshold: int = 3
    block_cooldown_hours: int = 6

    # --- llm -------------------------------------------------------------
    ollama_url: str = "http://127.0.0.1:11434"
    llm_provider: Literal["ollama", "lm_studio"] = "ollama"
    lm_studio_url: str = "http://127.0.0.1:1234"
    # Bearer token for an OpenAI-compatible endpoint that requires one — the Tin AI Hub's
    # model gateway issues one per module. Empty sends no Authorization header, as before.
    lm_studio_api_key: str = ""
    llm_model: str = "qwen3:8b"
    embed_model: str = "bge-m3"
    llm_enabled: bool = True
    llm_concurrency: int = 2
    llm_timeout_seconds: float = 120.0
    embedding_dim: int = 1024  # bge-m3; the local fallback matches this

    # --- telegram --------------------------------------------------------
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # --- ebay --------------------------------------------------------------
    # Free developer account -> client_credentials OAuth for the Browse API.
    # When absent, the ebay adapter falls back to scraping public search HTML.
    ebay_client_id: str = ""
    ebay_client_secret: str = ""

    # --- facebook marketplace --------------------------------------------
    # Cookie header copied from the user's own browser session.  Facebook
    # sources are opt-in and disabled by default; this secret stays in env and
    # is never persisted to the source configuration/database.
    facebook_cookie: str = ""

    # --- notifications ---------------------------------------------------
    digest_hour: int = 8
    digest_minute: int = 30
    quiet_hours_start: int = 22
    quiet_hours_end: int = 8
    default_drop_threshold_pct: float = 5.0

    # --- currency --------------------------------------------------------
    display_currency: str = "EUR"

    @property
    def sync_database_url(self) -> str:
        """Blocking driver URL (Alembic / scripts)."""
        return self.database_url.replace("+aiosqlite", "").replace("+asyncpg", "")

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
