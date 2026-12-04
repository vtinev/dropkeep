"""Bulgarian property regions and portal settlement choices."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from pricewatch.adapters._bg_realestate import SUPPORTED_CITIES
from pricewatch.core.places import area_key
from pricewatch.core.text import transliterate

REGIONS = SUPPORTED_CITIES


def matches_location(item, region: str | None, city: str | None) -> bool:
    """Match both city-first and oblast-first portal addresses, including old rows."""
    attrs = item.attrs or {}
    address = ", ".join(filter(None, [item.city, item.district, item.location]))
    if region:
        known = attrs.get("region")
        if known and area_key(known) != area_key(region):
            return False
        regional_address = re.search(r"(?:област|обл\.)\s*([^,]+)", address, re.I)
        if regional_address is None:
            regional_address = re.search(r"(?:^|,\s*)([^,]+?)\s+област(?:,|$)", address, re.I)
        if regional_address and area_key(regional_address[1]) != area_key(region):
            return False
        if not known and not regional_address and area_key(item.city) != area_key(region):
            return False
    if city:
        # Some portals put the oblast in city and the settlement in district.
        candidates = [item.city, item.district, *(item.location or "").split(",")]
        wanted = transliterate(area_key(city))
        return any(
            transliterate(area_key(candidate)) == wanted for candidate in candidates if candidate
        )
    return True


def parse_settlements(html: str, region_id: int) -> list[dict]:
    found = {}
    for link in HTMLParser(html).css("a[href]"):
        params = parse_qs(urlparse(link.attributes["href"]).query)
        if params.get("region_id") != [str(region_id)]:
            continue
        location = params.get("location_ids", [""])[0]
        label = link.css_first(".city-link__name")
        name = (label.text() if label else re.sub(r"\s*\(\d[\d\s]*\)\s*$", "", link.text())).strip()
        if location.isdigit() and name:
            found[location] = {"value": name, "id": int(location)}
    return sorted(found.values(), key=lambda item: item["value"])


async def settlements(region: str) -> list[dict]:
    # Use the existing fetcher's disk cache and rate limits for this public directory.
    from pricewatch.adapters.alo import CITY_IDS, AloBgAdapter

    region_id, _ = CITY_IDS[region.casefold()]
    adapter = AloBgAdapter()
    result = await adapter.fetch(
        f"https://www.alo.bg/obiavi/imoti-prodajbi/kashti-vili/byregion/?region_id={region_id}",
        ttl=86400,
    )
    if not result.ok:
        raise ValueError("Could not load towns and villages; enter the settlement name or retry")
    choices = parse_settlements(result.text, region_id)
    if not choices:
        raise ValueError("The location directory returned no towns or villages; please retry")
    return choices
