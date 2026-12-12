from dropkeep.core.enums import FetchTier
from dropkeep.scraping import fetcher as fetcher_module
from dropkeep.scraping.fetcher import Fetcher, TierUnavailableError


async def test_unavailable_configured_tier_falls_back_to_plain_http(monkeypatch) -> None:
    """A source set to a tier this install lacks still fetches over plain HTTP."""
    tried: list[FetchTier] = []

    async def attempt(self, url: str, tier: FetchTier, **kw):
        tried.append(tier)
        if tier != FetchTier.HTTP:
            raise TierUnavailableError(f"{tier.value} not installed")
        return 200, "<html>listing</html>", {}

    monkeypatch.setattr(Fetcher, "_attempt", attempt)
    monkeypatch.setattr(fetcher_module.gate, "slot", _no_wait_slot)

    result = await Fetcher().fetch(
        "https://example.test/search", FetchTier.STEALTH_HTTP, use_cache=False
    )

    assert result.ok and result.tier == FetchTier.HTTP
    assert tried[-1] == FetchTier.HTTP and FetchTier.FEED not in tried


class _NoWait:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> None:
        return None


def _no_wait_slot(url: str) -> _NoWait:
    return _NoWait()
