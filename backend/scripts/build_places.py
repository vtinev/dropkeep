"""Build pricewatch/core/bg_places.json from OpenStreetMap (one-off, run by hand).

    uv run python scripts/build_places.py                # Overpass only
    uv run python scripts/build_places.py --db ../data/pricewatch.db
        # also looks up, once, the district names stored listings use that the
        # Overpass data does not cover (Nominatim, 1 request per second)

Data © OpenStreetMap contributors, available under the ODbL.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pricewatch.adapters._bg_realestate import SUPPORTED_CITIES
from pricewatch.core import places

OUT = Path(places.__file__).with_name("bg_places.json")
UA = "PriceWatch/0.1 (self-hosted price tracker; one-off gazetteer build)"
OVERPASS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
NOMINATIM = "https://nominatim.openstreetmap.org/search"
ALIAS_TAGS = ("name:bg", "alt_name", "old_name", "official_name", "short_name", "loc_name")


def radius_km(city: str) -> int:
    return 22 if city == "София" else 15


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    dlat = math.radians(b[0] - a[0])
    dlon = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 6371 * math.hypot(dlat, dlon)


def overpass_city(client: httpx.Client, city: str) -> dict:
    meters = radius_km(city) * 1000
    query = f"""
[out:json][timeout:120];
node["place"~"^(city|town)$"]["name"="{city}"](41.2,22.3,44.3,28.7)->.c;
.c out;
(
  node(around.c:{meters})["place"~"^(suburb|quarter|neighbourhood|locality|village|hamlet|town)$"];
  way(around.c:{meters})["place"~"^(suburb|quarter|neighbourhood|village|hamlet)$"];
  relation(around.c:{meters})["place"~"^(suburb|quarter|neighbourhood)$"];
);
out center tags;
"""
    response = None
    for attempt in range(6):
        try:
            response = client.post(OVERPASS[attempt % len(OVERPASS)], data={"data": query})
        except httpx.HTTPError as exc:
            print(f"  {city}: {type(exc).__name__}, retrying", flush=True)
            time.sleep(10)
            continue
        if response.status_code in (429, 502, 503, 504):
            print(f"  {city}: HTTP {response.status_code}, retrying", flush=True)
            time.sleep(10 * (attempt + 1))
            continue
        break
    if response is None:
        raise RuntimeError(f"No response received for {city}")
    response.raise_for_status()
    elements = response.json()["elements"]
    centre = next(
        (
            e
            for e in elements
            if e["type"] == "node"
            and e["tags"].get("name") == city
            and e["tags"].get("place") in {"city", "town"}
        ),
        None,
    )
    if centre is None:
        raise RuntimeError(f"No city node for {city}")
    found: list[dict] = []
    for element in elements:
        tags = element.get("tags", {})
        name = tags.get("name")
        if element is centre or not name:
            continue
        lat = element.get("lat", element.get("center", {}).get("lat"))
        lon = element.get("lon", element.get("center", {}).get("lon"))
        if lat is None or lon is None:
            continue
        aliases = sorted(
            {a.strip() for tag in ALIAS_TAGS for a in tags.get(tag, "").split(";") if a.strip()}
            - {name}
        )
        item = {"name": name, "lat": round(lat, 5), "lon": round(lon, 5), "type": tags["place"]}
        if aliases:
            item["aliases"] = aliases
        found.append(item)
    found.sort(key=lambda item: (item["name"], item["type"]))
    return {"center": [round(centre["lat"], 5), round(centre["lon"], 5)], "places": found}


def stored_districts(db: Path) -> list[tuple[str, str]]:
    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = connection.execute(
        "SELECT DISTINCT city, district FROM listings WHERE kind = 'real_estate' "
        "AND city IS NOT NULL AND district IS NOT NULL"
    ).fetchall()
    connection.close()
    return [(city, district) for city, district in rows]


def nominatim(
    client: httpx.Client,
    city: str,
    district: str,
    centre: tuple[float, float],
    query: str | None = None,
) -> dict | None:
    d = 0.3
    response = client.get(
        NOMINATIM,
        params={
            "q": f"{query or district}, {city}",
            "format": "jsonv2",
            "countrycodes": "bg",
            "limit": 1,
            "accept-language": "bg",
            "viewbox": f"{centre[1] - d},{centre[0] + d},{centre[1] + d},{centre[0] - d}",
            "bounded": 1,
        },
    )
    time.sleep(1.2)
    response.raise_for_status()
    results = response.json()
    if not results:
        return None
    hit = results[0]
    lat, lon = float(hit["lat"]), float(hit["lon"])
    if distance_km(centre, (lat, lon)) > radius_km(city) + 5:
        return None
    kind = hit.get("addresstype") or hit.get("type") or "locality"
    if kind in {"city", "municipality", "county", "state"}:
        return None  # resolved to the whole city: no better than the city centre
    if kind not in {"suburb", "quarter", "neighbourhood", "village", "town", "hamlet"}:
        kind = "locality"
    return {
        "name": district.strip(),
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "type": kind,
        "source": "nominatim",
    }


def save(data: dict) -> None:
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path)
    parser.add_argument(
        "--skip-overpass", action="store_true", help="keep the existing file, only fill gaps"
    )
    parser.add_argument(
        "--refresh", action="store_true", help="fetch cities already in the file again"
    )
    args = parser.parse_args()

    data: dict = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    with httpx.Client(headers={"User-Agent": UA}, timeout=httpx.Timeout(100, connect=15)) as client:
        if not args.skip_overpass:
            for city in SUPPORTED_CITIES:
                if city in data and not args.refresh:
                    continue
                try:
                    result = overpass_city(client, city)
                except (httpx.HTTPError, RuntimeError) as exc:
                    print(f"{city}: skipped ({type(exc).__name__}); run again later", flush=True)
                    continue
                kept = [
                    p
                    for p in data.get(city, {}).get("places", [])
                    if p.get("source") == "nominatim"
                ]
                result["places"] += kept
                data[city] = result
                print(f"{city}: {len(result['places'])} places", flush=True)
                save(data)
                time.sleep(3)

        if args.db:
            places._cities.cache_clear()
            places.match_area.cache_clear()
            missing = [
                (city, district)
                for city, district in stored_districts(args.db)
                if city in data
                and places.area_key(district) != places.area_key(city)
                and places.match_area(city, district) is None
            ]
            print(f"Looking up {len(missing)} unmatched district names", flush=True)
            for city, district in missing:
                centre = tuple(data[city]["center"])
                hit = nominatim(client, city, district, centre)
                cleaned = places.area_key(district)
                if hit is None and cleaned and cleaned != district.casefold():
                    # "к.к. Златни пясъци" is found as "златни пясъци".
                    hit = nominatim(client, city, district, centre, query=cleaned)
                print(f"  {city} / {district}: {'found' if hit else 'not found'}", flush=True)
                if hit:
                    data[city]["places"].append(hit)
                    save(data)


if __name__ == "__main__":
    main()
