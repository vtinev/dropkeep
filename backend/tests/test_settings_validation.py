"""Pins the behaviour of settings validation: accepted values and error messages."""

import pytest
from fastapi import HTTPException

from pricewatch.api.routers.system import _validated_setting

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
