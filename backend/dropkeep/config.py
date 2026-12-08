"""Application settings, loaded from environment / .env."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


def _exists(path: Path) -> bool:
    """Path.exists() that treats an unreadable folder (owned by the container user) as empty."""
    try:
        return path.exists()
    except OSError:
        return False


_XDG_DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
DATA_DIR = (
    (REPO_ROOT / "data")
    if (REPO_ROOT / "backend" / "pyproject.toml").exists()
    # Installs from before the rename to Dropkeep keep their PriceWatch data folder.
    else next(
        (d for d in (_XDG_DATA / "dropkeep", _XDG_DATA / "pricewatch") if _exists(d)),
        _XDG_DATA / "dropkeep",
    )
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", Path(".env")),
        env_prefix="PW_",
        extra="ignore",
    )

    # --- storage ---------------------------------------------------------
    # SQLite by default (zero-ops, plenty for single-user scale). Swap to
    # postgresql+asyncpg://... and install the `postgres` extra for a server DB.
    database_url: str = ""
    data_dir: Path = DATA_DIR

    # --- api -------------------------------------------------------------
    # Bind locally by default; opt in to LAN exposure with PW_API_HOST=0.0.0.0.
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    # Single-user bearer token. Generated into .env on first `dropkeep init`.
    api_token: str = "change-me"  # noqa: S105 - placeholder default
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
    # Bearer token for an OpenAI-compatible endpoint that requires a key.
    lm_studio_api_key: str = ""
    llm_model: str = "qwen3:8b"
    # Multimodal model for reading brochure page images; empty uses `llm_model`.
    llm_vision_model: str = ""
    embed_model: str = "bge-m3"
    llm_enabled: bool = False
    llm_concurrency: int = 2
    llm_timeout_seconds: float = 120.0
    # A leaflet page with boxes is ~90 s on an 8B vision model, more when calls overlap.
    llm_vision_timeout_seconds: float = 600.0
    embedding_dim: int = 1024  # bge-m3; the local fallback matches this

    # --- brochures -------------------------------------------------------
    # Read products out of image-only brochure PDFs with the vision model, for
    # chains whose adapter opts in (Burlex). Needs a multimodal `llm_model` or
    # `llm_vision_model`; off, or with no model, brochures stay links only.
    brochure_extract_enabled: bool = True
    brochure_extract_max_pages: int = 40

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
    # sources are opt-in and disabled by default. It can also be set in
    # Settings, which stores it write-only in the settings table; it is never
    # part of a source's configuration or a configuration export.
    facebook_cookie: str = ""
    # Marketplace location slugs searched when a search names no city.
    # Facebook has no country-wide search: an unknown location silently falls
    # back to the account's (or, logged out, San Francisco's) area.
    facebook_cities: str = "sofia,plovdiv,varna,burgas"

    # --- notifications ---------------------------------------------------
    # Wall-clock zone for the digest time and quiet hours. Containers run on
    # UTC, so without this "22:00" would be read as UTC, not local time.
    timezone: str = "UTC"
    locale: str = "en-GB"
    # Public origin of the web app (e.g. https://dropkeep.example.com); used
    # for "Open in Dropkeep" links in Telegram. Empty leaves them out.
    public_url: str = ""
    # Deals in the daily digest: on/off, only things you watch or everything,
    # and how far below the usual price something must be.
    deal_alerts_enabled: bool = True
    deal_alerts_scope: Literal["interests", "all"] = "interests"
    deal_min_discount_pct: float = 20.0
    digest_hour: int = 8
    digest_minute: int = 30
    quiet_hours_start: int = 22
    quiet_hours_end: int = 8
    default_drop_threshold_pct: float = 5.0
    web_push_enabled: bool = False
    web_push_subject: str = ""

    @model_validator(mode="after")
    def storage(self):
        if not self.database_url:
            database = self.data_dir / "dropkeep.db"
            legacy = self.data_dir / "pricewatch.db"  # name before the rename to Dropkeep
            if _exists(legacy) and not _exists(database):
                database = legacy
            self.database_url = f"sqlite+aiosqlite:///{database}"
        return self

    @property
    def sync_database_url(self) -> str:
        """Blocking driver URL (Alembic / scripts)."""
        return self.database_url.replace("+aiosqlite", "").replace("+asyncpg", "")

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
