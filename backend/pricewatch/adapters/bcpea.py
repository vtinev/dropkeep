"""ЧСИ public auctions (sales.bcpea.org) - property sold by private enforcement agents.

The register of the Chamber of Private Enforcement Agents is plain server-rendered
HTML with query-string filters:

    https://sales.bcpea.org/properties?court=<id>&type=<id>&perpage=100&p=<page>

``court`` is a regional court; each one covers a whole oblast, so the city a
search names is matched against each lot's settlement after parsing. The list
cards carry everything stored (type, area, starting price, settlement, address,
enforcement agent, bidding period), so a crawl never opens detail pages.

Prices are *starting* prices for a court sale, not asking prices: listings carry
``attrs["auction"] = True`` and are left out of market medians and comparables.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime

from loguru import logger
from selectolax.lexbor import LexborNode as Node

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters._dates import MONTHS, SOFIA
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

BASE = "https://sales.bcpea.org"
PER_PAGE = 100

# Regional court ids from the site's own filter. "София" means Sofia city (28);
# Sofia province (27) is a different court.
COURTS: dict[str, int] = {
    "благоевград": 1,
    "бургас": 2,
    "варна": 3,
    "велико търново": 4,
    "видин": 5,
    "враца": 6,
    "габрово": 7,
    "добрич": 8,
    "кърджали": 9,
    "кюстендил": 10,
    "ловеч": 11,
    "монтана": 12,
    "пазарджик": 13,
    "перник": 14,
    "плевен": 15,
    "пловдив": 16,
    "разград": 17,
    "русе": 18,
    "силистра": 19,
    "сливен": 20,
    "смолян": 21,
    "софия": 28,
    "стара загора": 22,
    "търговище": 23,
    "хасково": 24,
    "шумен": 25,
    "ямбол": 26,
}

# Site type label -> (site type id, canonical property type, rooms).
SITE_TYPES: dict[str, tuple[int, str | None, int | None]] = {
    "едностаен апартамент": (1, "apartment", 1),
    "двустаен апартамент": (2, "apartment", 2),
    "тристаен апартамент": (3, "apartment", 3),
    "многостаен апартамент": (4, "apartment", None),
    "мезонет": (5, "maisonette", None),
    "ателие, таван": (6, "studio", None),
    "вила": (7, "villa", None),
    "гараж": (8, "garage", None),
    "етаж от къща": (9, "house_floor", None),
    "къща": (10, "house", None),
    "стая": (11, "apartment", 1),
    "магазин": (12, "shop", None),
    "офис": (13, "office", None),
    "заведение": (14, "restaurant", None),
    "парцел": (15, "plot", None),
    "земеделска земя": (16, "land", None),
    "земеделски имот": (17, "land", None),
    "склад": (18, "warehouse", None),
    "фабрика": (19, "industrial", None),
    "хотел": (20, "hotel", None),
    "търговски имот": (21, "shop", None),
    "производствен имот": (22, "industrial", None),
    "бензиностанция": (23, "industrial", None),
    "газстанция": (24, "industrial", None),
    "автомивка": (25, "industrial", None),
    "паркомясто": (26, "garage", None),
    "други": (27, None, None),
    "жилищна сграда": (28, "house", None),
    "парцел с къща": (29, "house", None),
    "къща с парцел": (30, "house", None),
    "обособена част": (31, None, None),
}
_APARTMENT_IDS = {1: 1, 2: 2, 3: 3, 4: 4}  # site id -> rooms (4 = four or more)

_POSTED_RE = re.compile(r"(\d{1,2})\s+(\S+)\s+(\d{4})\D*?(\d{1,2}):(\d{2})")
_PERIOD_RE = re.compile(r"от\s+(\d{2}\.\d{2}\.\d{4})\s+до\s+(\d{2}\.\d{2}\.\d{4})")
# "ж.к. Младост", "кв. Галата", "м-т Боровец"; never "кв.м" (square metres).
_DISTRICT_RE = re.compile(
    r"(?<![\w.])(?:ж\.\s*к\.|жк\.?|кв\.(?!\s*м)|квартал|м-т|местност|к\.\s*к\.|с\.\s*о\.)\s*[\"„“]?"
    r"([А-Яа-яA-Za-z][^,\"„“№:;()]{2,40})",
    re.IGNORECASE,
)
# Municipal districts ("район Приморски") are coarser; used only as a fallback.
_RAYON_RE = re.compile(r"(?<![\w.])район\s+([А-Яа-я][А-Яа-я -]{2,30})", re.IGNORECASE)
_SETTLEMENT_RE = re.compile(r"^(?:гр\.|с\.|град|село)\s*", re.IGNORECASE)
# "1/2 /една втора/ ид. част", "3/8 ид.ч." - only a share of the property is sold.
_SHARE_RE = re.compile(r"(\d+\s*/\s*\d+)[^.]{0,40}?ид(?:еални|\.)\s*ч", re.IGNORECASE)


def type_ids_for(filters: Filters) -> list[int | None]:
    """Site type ids to search; [None] searches every type in one pass."""
    wanted = filters.wanted_property_types()
    if not wanted:
        return [None]
    ids: list[int] = []
    for ptype in wanted:
        if ptype == "apartment" and (filters.min_rooms or filters.max_rooms):
            low, high = filters.min_rooms or 1, filters.max_rooms or 99
            ids += [
                i
                for i, rooms in _APARTMENT_IDS.items()
                if low <= rooms <= high or (rooms == 4 and high >= 4)
            ]
            continue
        ids += [site_id for site_id, canonical, _ in SITE_TYPES.values() if canonical == ptype]
    return list(dict.fromkeys(ids)) or [None]


def _number(text: str | None) -> float | None:
    if not text:
        return None
    found = re.search(r"\d+(?:[.,]\d+)?", re.sub(r"[\s ]", "", text))
    return float(found.group(0).replace(",", ".")) if found else None


def _date(text: str) -> str | None:
    try:
        return datetime.strptime(text, "%d.%m.%Y").date().isoformat()
    except ValueError:
        return None


def parse_posted(text: str | None) -> datetime | None:
    found = _POSTED_RE.search(text or "")
    if not found:
        return None
    day, month_name, year, hour, minute = found.groups()
    month = MONTHS.get(month_name.casefold())
    if month is None:
        return None
    return datetime(int(year), month, int(day), int(hour), int(minute), tzinfo=SOFIA)


def settlement(text: str | None) -> str | None:
    if not text:
        return None
    return _SETTLEMENT_RE.sub("", text).strip() or None


def district_from_address(address: str | None) -> str | None:
    found = _DISTRICT_RE.search(address or "") or _RAYON_RE.search(address or "")
    if not found:
        return None
    return found.group(1).strip(" .") or None


def _photo(src: str | None) -> str | None:
    """Full-size photo URL; None for the site's "no photo" placeholder."""
    if not src or "placeholder" in src:
        return None
    return P.absolute_url(BASE, src.split("?")[0])


def partial_share(description: str | None) -> str | None:
    found = _SHARE_RE.search(description or "")
    return re.sub(r"\s", "", found.group(1)) if found else None


def _labels(node: Node) -> dict[str, str]:
    labels: dict[str, str] = {}
    for group in node.css(".label__group"):
        label, info = group.css_first(".label"), group.css_first(".info")
        if label and info:
            labels.setdefault(P.text_of(label).casefold(), P.text_of(info))
    return labels


def _item(
    external_id: str,
    type_label: str,
    area: float | None,
    price_text: str,
    posted: str | None,
    labels: dict[str, str],
    images: list[str],
    description: str | None = None,
) -> RawItem:
    _, property_type, rooms = SITE_TYPES.get(type_label.casefold(), (None, None, None))
    currency = "BGN" if "лв" in price_text.lower() else "EUR"
    place = labels.get("населено място")
    address = labels.get("адрес")
    period = _PERIOD_RE.search(labels.get("срок", ""))
    area_text = f"{area:g} кв.м" if area else None
    share = partial_share(description)
    title = ", ".join(
        filter(
            None,
            [
                f"{share} ид. ч. от {type_label.lower()}" if share else type_label,
                area_text,
                address or place,
            ],
        )
    )
    floor = _number(labels.get("етаж"))
    attrs = {
        "auction": True,
        "sale": "public_auction",
        "price_basis": "starting_price",
        "property_type_bg": type_label,
        "court": labels.get("окръжен съд"),
        "enforcement_agent": labels.get("частен съдебен изпълнител"),
        "bidding_from": _date(period.group(1)) if period else None,
        "bidding_to": _date(period.group(2)) if period else None,
        "announcement_at": labels.get("обявяване на"),
        "construction": labels.get("тип строителство"),
        "partial_share": share,
    }
    return RawItem(
        external_id=external_id,
        url=f"{BASE}/properties/{external_id}",
        title=title,
        price=_number(price_text),
        currency=currency,
        image_url=images[0] if images else None,
        images=images,
        description=P.clean_text(description, 4000) if description else None,
        seller=labels.get("частен съдебен изпълнител"),
        condition=Condition.UNKNOWN,
        posted_at=parse_posted(posted),
        location=address or place,
        city=settlement(place),
        district=district_from_address(address),
        property_type=property_type,
        area_m2=area,
        rooms=rooms,
        floor=int(floor) if floor is not None else None,
        attrs={k: v for k, v in attrs.items() if v not in (None, "", "Няма")},
    )


def parse_card(node: Node) -> RawItem | None:
    """One `.item__group` card from a list page."""
    link = node.css_first('a[href^="/properties/"]')
    found = re.search(r"/properties/(\d+)", link.attributes.get("href") or "") if link else None
    if not found:
        return None
    image = P.select_attr(node, ".col--image img", "src")
    return _item(
        found.group(1),
        P.select_text(node, ".header .title") or "Имот",
        _number(P.select_text(node, ".header .category")),
        P.select_text(node, ".content--price .price") or "",
        P.select_text(node, ".header .date"),
        _labels(node),
        # The thumbnail carries a resize query; the bare path is the full photo.
        [photo] if (photo := _photo(image)) else [],
    )


def parse_detail(html: str, url: str) -> RawItem | None:
    """A lot's own page: same facts plus every photo and the full description."""
    found = re.search(r"/properties/(\d+)", url)
    tree = P.parse_html(html)
    body = tree.css_first(".item__expanded")
    header = tree.css_first(".menu__wrapper--expanded .item__wrapper")
    if not found or body is None or header is None:
        return None
    labels = _labels(body)
    description_node = body.css_first(".label__group-description .info")
    images = [
        photo for a in body.css("a.item-image") if (photo := _photo(a.attributes.get("href")))
    ]
    type_label = next(
        (
            P.text_of(n)
            for n in header.css(".title")
            if "title--price" not in (n.attributes.get("class") or "")
        ),
        "Имот",
    )
    return _item(
        found.group(1),
        type_label,
        _number(labels.get("площ")),
        P.select_text(header, ".price") or "",
        P.select_text(header, ".date"),
        labels,
        list(dict.fromkeys(images)),
        P.text_of(description_node) if description_node else None,
    )


class BcpeaAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="bcpea",
        name="ЧСИ търгове",
        kind=SourceKind.REAL_ESTATE,
        base_url=BASE,
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=360,
        cache_ttl_seconds=3600,
        notes="Court sales by private enforcement agents (sales.bcpea.org); prices are starting bids.",
    )
    listing_kind = ListingKind.REAL_ESTATE

    @staticmethod
    def court_for(city: str | None) -> int | None:
        return COURTS.get(city.strip().casefold()) if city else None

    @staticmethod
    def list_url(court: int | None, type_id: int | None, page: int) -> str:
        params = [f"court={court}" if court else None, f"type={type_id}" if type_id else None]
        return f"{BASE}/properties?" + "&".join(
            filter(None, [*params, f"perpage={PER_PAGE}", f"p={page}"])
        )

    @staticmethod
    def matches(item: RawItem, filters: Filters) -> bool:
        # A court covers a whole oblast; a city search keeps that city's lots only.
        if (
            not filters.region
            and filters.city
            and (item.city or "").casefold() != filters.city.strip().casefold()
        ):
            return False
        wanted = filters.wanted_property_types()
        if wanted and item.property_type not in wanted:
            return False
        return bg.within_filters(item, filters)

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        court = 27 if filters.region == "София" else self.court_for(filters.region or filters.city)
        if filters.city and court is None:
            logger.info("bcpea: no regional court for {}", filters.city)
            return
        seen: set[str] = set()
        count = 0
        for type_id in type_ids_for(filters):
            for page in range(1, max(1, filters.max_pages) + 1):
                url = self.list_url(court, type_id, page)
                result = await self.fetch(url)
                if not result.ok:
                    if result.blocked:
                        logger.warning("bcpea: blocked fetching {}", url)
                    return
                cards = P.parse_html(result.text).css(".item__group")
                if not cards:
                    # An empty category is a normal page; a page without the
                    # list markup at all means the layout changed.
                    if (
                        page == 1
                        and "item__group" not in result.text
                        and "properties?" not in result.text
                    ):
                        self.degraded = True
                        logger.warning("bcpea: listing layout not found on {}", url)
                    break
                for card in cards:
                    item = parse_card(card)
                    if item is None or item.external_id in seen:
                        continue
                    seen.add(item.external_id)
                    if query and query.casefold() not in item.title.casefold():
                        continue
                    if filters.region:
                        item.attrs["region"] = filters.region
                    if not self.matches(item, filters):
                        continue
                    yield item
                    count += 1
                    if count >= filters.limit:
                        return
                if len(cards) < PER_PAGE:
                    break

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        async for item in self.crawl(query, filters):
            yield item

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        return parse_detail(result.text, url) if result.ok else None
