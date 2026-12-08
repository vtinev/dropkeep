"""Pins the behaviour of settings validation: accepted values and error messages."""

import pytest
from fastapi import HTTPException

from dropkeep.api.routers.system import _validated_setting

ACCEPTED = [
    ("digest_hour", 0, 0),
    ("quiet_hours_end", 23, 23),
    ("digest_minute", 59, 59),
    ("default_drop_threshold_pct", 5, 5.0),
    ("llm_enabled", True, True),
    ("deal_alerts_enabled", False, False),
    ("deal_alerts_scope", "all", "all"),
    ("deal_min_discount_pct", 15, 15.0),
    ("public_url", " https://example.com/app/ ", "https://example.com/app"),
    ("public_url", None, ""),
    ("llm_provider", "lm_studio", "lm_studio"),
    ("lm_studio_url", "http://127.0.0.1:1234", "http://127.0.0.1:1234"),
    ("llm_model", "  qwen3:8b ", "qwen3:8b"),
    ("telegram_chat_id", "12345", "12345"),
    ("ebay_client_secret", "  PRD-abc  ", "PRD-abc"),
    ("facebook_cookie", None, ""),
    ("ollama_url", "http://192.168.1.5:11434", "http://192.168.1.5:11434"),
    ("llm_vision_model", "  ", ""),
    ("llm_vision_model", "qwen3-vl-8b", "qwen3-vl-8b"),
    ("brochure_extract_max_pages", 40, 40),
    ("default_rate_limit_rps", 1, 1.0),
    ("max_retries", 2, 2),
    ("http_cache_ttl_seconds", 0, 0),
    ("user_agent", " Mozilla/5.0 test ", "Mozilla/5.0 test"),
]

REJECTED = [
    ("digest_hour", 24, "digest_hour must be an integer from 0 to 23"),
    ("quiet_hours_start", True, "quiet_hours_start must be an integer from 0 to 23"),
    ("digest_minute", 60, "digest_minute must be an integer from 0 to 59"),
    ("default_drop_threshold_pct", 101, "default_drop_threshold_pct must be from 0 to 100"),
    ("default_drop_threshold_pct", True, "default_drop_threshold_pct must be from 0 to 100"),
    ("llm_enabled", 1, "llm_enabled must be a boolean"),
    ("deal_alerts_scope", "some", "deal_alerts_scope must be interests or all"),
    ("deal_min_discount_pct", 10, "deal_min_discount_pct must be from 15 to 90"),
    ("public_url", "example.com", "public_url must be a full HTTP(S) address or empty"),
    ("llm_provider", "openai", "llm_provider must be ollama or lm_studio"),
    ("lm_studio_url", "localhost", "lm_studio_url must be a full HTTP(S) URL"),
    ("embed_model", "  ", "embed_model must be 1-200 characters"),
    ("ollama_url", "11434", "ollama_url must be a full HTTP(S) URL"),
    ("max_retries", 2.5, "max_retries must be from 0 to 8"),
    ("default_rate_limit_rps", 0, "default_rate_limit_rps must be from 0.01 to 5"),
    ("http_timeout_seconds", True, "http_timeout_seconds must be from 5 to 180"),
    ("user_agent", "", "user_agent must be one line of 1-400 characters"),
    ("facebook_cities", "a\nb", "facebook_cities must be one line of up to 500 characters"),
    ("facebook_cookie", "x" * 8001, "facebook_cookie is too long"),
]


@pytest.mark.parametrize(("key", "value", "expected"), ACCEPTED)
def test_accepted_settings_are_normalised(key, value, expected):
    result = _validated_setting(key, value)
    assert result == expected and type(result) is type(expected)


@pytest.mark.parametrize(("key", "value", "message"), REJECTED)
def test_rejected_settings_explain_why(key, value, message):
    with pytest.raises(HTTPException) as caught:
        _validated_setting(key, value)
    assert (caught.value.status_code, caught.value.detail) == (422, message)


def test_long_values_are_truncated():
    assert len(_validated_setting("public_url", "https://example.com/" + "a" * 400)) == 300
    assert len(_validated_setting("lm_studio_url", "http://h/" + "a" * 600)) == 500


@pytest.fixture
async def session(tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from dropkeep.core.models import Base

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'settings.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def test_secrets_are_write_only_and_applied(session, monkeypatch):
    from dropkeep.api.routers import system
    from dropkeep.config import settings

    for key in ("ebay_client_id", "ebay_client_secret", "facebook_cookie", "max_retries"):
        monkeypatch.setattr(settings, key, getattr(settings, key))
    out = await system.update_settings(
        session,
        system.SettingsPatch(
            values={
                "ebay_client_id": "App-123",
                "ebay_client_secret": "secret-value",
                "facebook_cookie": "c_user=1; xs=2",
                "max_retries": 1,
            }
        ),
    )
    assert out["ebay_client_secret"] is True
    assert out["facebook_cookie"] is True
    assert out["ebay_client_id"] == "App-123"  # an id, not a secret
    assert "secret-value" not in str(out) and "xs=2" not in str(out)
    assert (settings.ebay_client_secret, settings.facebook_cookie, settings.max_retries) == (
        "secret-value",
        "c_user=1; xs=2",
        1,
    )

    cleared = await system.update_settings(
        session, system.SettingsPatch(values={"facebook_cookie": ""})
    )
    assert cleared["facebook_cookie"] is False
    assert settings.facebook_cookie == ""


def test_secrets_never_travel_in_a_configuration_export():
    from dropkeep.api.routers import system, transfer

    assert not system.SECRETS & transfer.PORTABLE_SETTINGS
    assert "ebay_client_id" not in transfer.PORTABLE_SETTINGS


def test_every_runtime_key_is_editable_and_loaded_at_startup():
    from dropkeep.api.routers import system

    assert set(system.RUNTIME_KEYS) <= set(system.EDITABLE)
    assert {"facebook_cookie", "ebay_client_secret", "ollama_url"} <= set(system.RUNTIME_KEYS)
    assert "telegram_bot_token" not in system.RUNTIME_KEYS
