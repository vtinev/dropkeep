"""Static chain catalogue: display names, store type and brand colour.

The UI groups store filters by `segment`, and `promos.categorize` falls back to
the segment's default category when a title gives no hint.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from pricewatch.core.enums import PromoCategory


@dataclass(frozen=True, slots=True)
class Chain:
    slug: str
    name: str
    segment: str  # supermarket | cash_carry | diy | home | drugstore | electronics
    website: str
    color: str  # brand colour for the store dot in the UI

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


SEGMENTS: dict[str, tuple[str, PromoCategory]] = {
    "supermarket": ("Supermarkets", PromoCategory.GROCERIES),
    "cash_carry": ("Cash & carry", PromoCategory.GROCERIES),
    "diy": ("DIY & building", PromoCategory.DIY),
    "home": ("Home & furniture", PromoCategory.HOME),
    "drugstore": ("Drugstores", PromoCategory.HOUSEHOLD),
    "electronics": ("Electronics", PromoCategory.ELECTRONICS),
}

_ALL = [
    Chain("lidl", "Lidl", "supermarket", "https://www.lidl.bg", "#0050aa"),
    Chain("kaufland", "Kaufland", "supermarket", "https://www.kaufland.bg", "#e10915"),
    Chain("billa", "BILLA", "supermarket", "https://www.billa.bg", "#ffd500"),
    Chain("fantastico", "Fantastico", "supermarket", "https://www.fantastico.bg", "#e4032e"),
    Chain("tmarket", "T MARKET", "supermarket", "https://tmarket.bg", "#d71920"),
    Chain("burlex", "Burlex", "supermarket", "https://burlex.bg", "#00873e"),
    Chain("mymarket", "My Market", "supermarket", "https://www.my-market.bg", "#e30613"),
    Chain("cba", "CBA", "supermarket", "https://cba.bg", "#e2001a"),
    Chain("metro", "METRO", "cash_carry", "https://www.metro.bg", "#003d7c"),
    Chain("praktiker", "Praktiker", "diy", "https://praktiker.bg", "#ffcc00"),
    Chain("mrbricolage", "Mr. Bricolage", "diy", "https://mr-bricolage.bg", "#e2231a"),
    Chain("homemax", "HomeMax", "diy", "https://home-max.bg", "#e30613"),
    Chain("bauhaus", "BAUHAUS", "diy", "https://www.bauhaus.bg", "#e2001a"),
    Chain("ikea", "IKEA", "home", "https://www.ikea.bg", "#0058a3"),
    Chain("jysk", "JYSK", "home", "https://jysk.bg", "#143c8c"),
    Chain("aiko", "Aiko", "home", "https://aiko-bg.com", "#e5007d"),
    Chain("pepco", "Pepco", "home", "https://pepco.bg", "#0093d0"),
    Chain("dm", "dm", "drugstore", "https://www.dm-drogeriemarkt.bg", "#002878"),
    Chain("lilly", "Lilly Drogerie", "drugstore", "https://lillydrogerie.bg", "#e4007c"),
    Chain("technopolis", "Technopolis", "electronics", "https://www.technopolis.bg", "#e30613"),
    Chain("technomarket", "Technomarket", "electronics", "https://www.technomarket.bg", "#e2001a"),
    Chain("zora", "Zora", "electronics", "https://zora.bg", "#ed1c24"),
]

CHAINS: dict[str, Chain] = {chain.slug: chain for chain in _ALL}


def chain_name(slug: str) -> str:
    chain = CHAINS.get(slug)
    return chain.name if chain else slug


def default_category(slug: str) -> PromoCategory:
    chain = CHAINS.get(slug)
    if chain is None:
        return PromoCategory.OTHER
    return SEGMENTS[chain.segment][1]
