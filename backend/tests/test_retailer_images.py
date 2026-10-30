from pathlib import Path

from pricewatch.adapters.retailers import JarComputersAdapter


def test_jar_search_does_not_use_loading_gif_as_product_photo():
    markup = (
        Path(__file__).parents[1] / "pricewatch/adapters/fixtures/jarcomputers_search.html"
    ).read_text()
    items = JarComputersAdapter().parse_search(markup, "https://www.jarcomputers.com/search")
    assert items
    assert all(item.image_url is None for item in items)


def test_retailer_prefers_lazy_photo_over_placeholder():
    markup = '''<li class="sProduct"><a class="plttl" href="/monitor.html">Monitor</a>
        <img src="/images/loading2.gif?ts=123" data-src="/monitor.jpg">
        <p class="price">800 EUR</p></li>'''
    item, = JarComputersAdapter().parse_search(markup, "https://www.jarcomputers.com/search")
    assert item.image_url == "https://www.jarcomputers.com/monitor.jpg"
