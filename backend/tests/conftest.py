import os
import tempfile
from pathlib import Path

import pytest

# Keep test runs out of the real data directory (its cache, database and backups).
# This must be set before anything imports pricewatch.config.
_DATA_DIR = tempfile.TemporaryDirectory(prefix="pricewatch-tests-")
os.environ["PW_DATA_DIR"] = _DATA_DIR.name
os.environ["PW_DATABASE_URL"] = ""

import json  # noqa: E402
import time  # noqa: E402

from pricewatch.promos.query import forget_primary_sources  # noqa: E402

# A fresh exchange-rate cache keeps every test off the network.
(Path(_DATA_DIR.name) / "fx_rates.json").write_text(
    json.dumps({"fetched_at": time.time() + 86_400, "rates": {"USD": "1.25", "GBP": "0.8"}})
)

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


@pytest.fixture(autouse=True)
def _base_display_currency():
    """The display currency is process-wide; start and leave every test on the base."""
    from pricewatch.core import currency

    currency.set_display_currency(None)
    yield
    currency.set_display_currency(None)
