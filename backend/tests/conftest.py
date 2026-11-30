from pathlib import Path

import pytest

from pricewatch.promos.query import forget_primary_sources

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _fresh_promotion_caches():
    """Each test builds its own database; don't let one see another's sources."""
    forget_primary_sources()
    yield


@pytest.fixture(autouse=True)
def _restore_runtime_settings():
    """Some code paths write preferences into the live settings; undo that per test."""
    from pricewatch.config import settings

    keys = ("locale", "timezone", "llm_enabled")
    saved = {key: getattr(settings, key) for key in keys}
    yield
    for key, value in saved.items():
        setattr(settings, key, value)


@pytest.fixture(autouse=True)
def _restore_installed_adapters(monkeypatch):
    """Pack refreshes replace the global store registry; give each test the original."""
    from pricewatch.adapters import base

    monkeypatch.setattr(base, "_INSTALLED", base._INSTALLED)
