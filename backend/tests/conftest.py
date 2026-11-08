import pytest

from pricewatch.promos.query import forget_primary_sources


@pytest.fixture(autouse=True)
def _fresh_promotion_caches():
    """Each test builds its own database; don't let one see another's sources."""
    forget_primary_sources()
    yield
