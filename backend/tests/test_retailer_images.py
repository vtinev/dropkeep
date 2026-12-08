import pytest

from dropkeep.adapters.retailers import JarComputersAdapter
from dropkeep.core.enums import FetchTier
from dropkeep.core.schemas import Filters
from dropkeep.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES


def test_jar_search_does_not_use_loading_gif_as_product_photo():
    markup = (FIXTURES / "jarcomputers_search.html").read_text()
    items = JarComputersAdapter().parse_search(markup, "https://www.jarcomputers.com/search")
    assert items
    assert all(item.image_url is None for item in items)


def test_retailer_prefers_lazy_photo_over_placeholder():
    markup = """<li class="sProduct"><a class="plttl" href="/monitor.html">Monitor</a>
        <img src="/images/loading2.gif?ts=123" data-src="/monitor.jpg">
        <p class="price">800 EUR</p></li>"""
    (item,) = JarComputersAdapter().parse_search(markup, "https://www.jarcomputers.com/search")
    assert item.image_url == "https://www.jarcomputers.com/monitor.jpg"


async def test_jar_search_loads_each_photo_from_product_details(monkeypatch):
    adapter = JarComputersAdapter()
    markup = "".join(
        f'''<li class="sProduct"><a class="plttl" href="/monitor-{sku}.html">Monitor {sku}</a>
        <input name="code" value="{sku}"><img src="/images/loading2.gif?ts=123">
        <p class="price">800 EUR</p></li>'''
        for sku in ("SKU1", "SKU2", "SKU3")
    )
    requests = []

    async def fetch(url, **kwargs):
        requests.append(url)
        if "/search?" in url:
            return FetchResult(url, 200, markup, FetchTier.HTTP)
        sku = kwargs["data"]["code"]
        assert url.endswith(f"?code={sku}")
        assert kwargs["method"] == "POST"
        assert kwargs["headers"]["X-Requested-With"] == "XMLHttpRequest"
        return FetchResult(
            url, 200, f'{{"thumb":"https://p.jarcomputers.com/{sku}.webp"}}', FetchTier.HTTP
        )

    monkeypatch.setattr(adapter, "fetch", fetch)
    items = [item async for item in adapter.search("monitor", Filters(limit=2))]
    assert [item.image_url for item in items] == [
        "https://p.jarcomputers.com/SKU1.webp",
        "https://p.jarcomputers.com/SKU2.webp",
    ]
    assert len(requests) == 3


@pytest.mark.parametrize(
    "status,body", [(200, "not JSON"), (200, '{"thumb":""}'), (503, "Unavailable")]
)
async def test_jar_photo_failure_keeps_the_product(monkeypatch, status, body):
    adapter = JarComputersAdapter()
    markup = """<li class="sProduct"><a class="plttl" href="/monitor.html">Monitor</a>
        <input name="code" value="SKU1"><img src="/images/loading2.gif">
        <p class="price">800 EUR</p></li>"""

    async def fetch(url, **kwargs):
        if "/search?" in url:
            return FetchResult(url, 200, markup, FetchTier.HTTP)
        return FetchResult(url, status, body, FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    (item,) = [item async for item in adapter.search("monitor", Filters(max_pages=1))]
    assert item.title == "Monitor" and item.price == 800
    assert item.image_url is None


async def test_failed_first_search_page_is_an_error_not_no_results(monkeypatch) -> None:
    from dropkeep.adapters.retailers import ArdesAdapter

    adapter = ArdesAdapter()

    async def fetch(url, **_kw):
        return FetchResult(url, 0, "", FetchTier.BROWSER, error="all tiers unavailable")

    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(RuntimeError, match=r"ardes: search failed .*all tiers unavailable"):
        [item async for item in adapter.search("ssd", Filters(limit=5))]
