"""Text normalisation shared by matching, dedup and search.

Bulgarian listings mix Cyrillic and Latin freely ("Айфон 15 Про" / "iPhone 15
Pro" / "iphone15pro"), so normalisation transliterates to a single alphabet
before anything is compared or embedded.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Cyrillic -> Latin, ordered so multi-character sequences match first.
_TRANSLIT = [
    ("щ", "sht"),
    ("ш", "sh"),
    ("ч", "ch"),
    ("ц", "ts"),
    ("ю", "yu"),
    ("я", "ya"),
    ("ж", "zh"),
    ("ъ", "a"),
    ("ь", "y"),
    ("й", "y"),
    ("а", "a"),
    ("б", "b"),
    ("в", "v"),
    ("г", "g"),
    ("д", "d"),
    ("е", "e"),
    ("з", "z"),
    ("и", "i"),
    ("к", "k"),
    ("л", "l"),
    ("м", "m"),
    ("н", "n"),
    ("о", "o"),
    ("п", "p"),
    ("р", "r"),
    ("с", "s"),
    ("т", "t"),
    ("у", "u"),
    ("ф", "f"),
    ("х", "h"),
]

# Marketing words that carry no identity information. Written in their source
# alphabet for readability; the set is transliterated at import time because
# stopword removal runs *after* transliteration.
_STOPWORDS_SOURCE = {
    "нов",
    "нова",
    "ново",
    "нови",
    "промоция",
    "оферта",
    "безплатна",
    "доставка",
    "гаранция",
    "разпродажба",
    "най",
    "добра",
    "цена",
    "лв",
    "бг",
    "промо",
    "употребяван",
    "отличен",
    "перфектен",
    "спешно",
    "продавам",
    "new",
    "sale",
    "free",
    "shipping",
    "warranty",
    "official",
    "original",
    "best",
    "price",
    "buy",
    "online",
    "store",
    "shop",
    "bg",
    "eu",
    "brand",
}

_UNIT_FIXES = [
    (re.compile(pattern), repl)
    for pattern, repl in (
        (r"\b(\d+)\s*(gb|гб|гигабайта?)\b", r"\1gb"),
        (r"\b(\d+)\s*(tb|тб|терабайта?)\b", r"\1tb"),
        (r"\b(\d+)\s*(mb|мб)\b", r"\1mb"),
        (r"\b(\d+)\s*(mah|мач)\b", r"\1mah"),
        (r"\b(\d+)\s*(инча|инч|inch|\"|”)\b", r"\1in"),
        (r"\b(\d+)\s*(hz|хц|херца?)\b", r"\1hz"),
        (r"\b(\d+)\s*(w|вата?)\b", r"\1w"),
    )
]

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")


def transliterate(text: str) -> str:
    """Cyrillic -> Latin, leaving Latin text untouched."""
    lowered = text.lower()
    for cyr, lat in _TRANSLIT:
        lowered = lowered.replace(cyr, lat)
    return lowered


_STOPWORDS = {transliterate(w) for w in _STOPWORDS_SOURCE} | _STOPWORDS_SOURCE


def strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )


# Matching normalises the same titles over and over (each offer against up to
# 200 candidates, each watch against every new listing).
@lru_cache(maxsize=65536)
def normalize(text: str | None, drop_stopwords: bool = True) -> str:
    """Canonical form used for equality checks, fuzzy scoring and embeddings."""
    if not text:
        return ""
    out = transliterate(strip_accents(text.lower()))
    for pattern, repl in _UNIT_FIXES:
        out = pattern.sub(repl, out)
    out = _PUNCT_RE.sub(" ", out)
    out = _WS_RE.sub(" ", out).strip()
    if drop_stopwords:
        out = " ".join(w for w in out.split() if w not in _STOPWORDS and len(w) > 1)
    return out


def tokens(text: str | None) -> set[str]:
    return set(normalize(text).split())


@lru_cache(maxsize=65536)
def extract_model_codes(text: str | None) -> frozenset[str]:
    """Alphanumeric identifiers ('sm-a546b', 'rtx4070', '15pro') that are strong
    evidence two titles describe the same product."""
    if not text:
        return frozenset()
    return frozenset(
        token
        for token in normalize(text, drop_stopwords=False).split()
        if any(c.isdigit() for c in token) and (any(c.isalpha() for c in token) or len(token) >= 4)
    )


_PRODUCT_FAMILY_RE = re.compile(
    r"\b(rtx|gtx|rx|arc)\s*(\d{3,4})\s*(ti|super|xtx|xt)?\b", re.IGNORECASE
)
# "Nvidia 3090" / "Radeon 7900 XTX" without the family prefix.
_BRANDED_GPU_RE = re.compile(
    r"\b(nvidia|geforce|radeon)\s+(\d{4})\s*(ti|super|xtx|xt)?\b", re.IGNORECASE
)
_CAPACITY_RE = re.compile(r"\b\d+(?:gb|tb)\b")
_NUMBER_RE = re.compile(r"\b\d{2,6}\b")
_ACCESSORY_WORDS = {
    "adapter",
    "backplate",
    "bracket",
    "cable",
    "case",
    "cooler",
    "dock",
    "fan",
    "heatsink",
    "holder",
    "manual",
    "riser",
    "stand",
    "waterblock",
    "water",
    "block",
    "ventilator",
    "ohladitel",
    "stoyka",
    "kabel",
    "kutia",
    "radiator",
    "voden",
    "blok",
    "perka",
    "termopad",
}
_COMPLETE_SYSTEM_WORDS = {
    "computer",
    "desktop",
    "laptop",
    "notebook",
    "pc",
    "system",
    "workstation",
    "kompyutar",
    "geymarski",
    "konfiguratsiya",
}


def product_identity(text: str | None) -> set[str]:
    """Extract variant-defining model/capacity tokens used by strict search."""
    norm = normalize(text, drop_stopwords=False)
    identities = set(extract_model_codes(norm))
    family_numbers: set[str] = set()
    for match in _PRODUCT_FAMILY_RE.finditer(norm):
        family, number, suffix = match.groups()
        family_numbers.add(number)
        identities.add(f"{family}{number}{suffix or ''}")
    for match in _BRANDED_GPU_RE.finditer(norm):
        brand, number, suffix = match.groups()
        if number in family_numbers:
            continue
        family = "rx" if brand.lower() == "radeon" else "rtx" if int(number) >= 2000 else "gtx"
        family_numbers.add(number)
        identities.add(f"{family}{number}{(suffix or '').lower()}")
    identities.update(_CAPACITY_RE.findall(norm))
    identities.update(number for number in _NUMBER_RE.findall(norm) if number not in family_numbers)
    identities.difference_update(family_numbers)
    return identities


def search_relevance(query: str | None, title: str | None) -> float:
    """Strict search score: requested model and capacity identities must match."""
    query_norm, title_norm = normalize(query), normalize(title)
    if not query_norm or not title_norm:
        return 0.0
    query_tokens, title_tokens = set(query_norm.split()), set(title_norm.split())
    if title_tokens & _ACCESSORY_WORDS and not query_tokens & _ACCESSORY_WORDS:
        return 0.0

    wanted, offered = product_identity(query), product_identity(title)
    # A capacity the seller left out is not a mismatch ("RTX 3090 Trinity" is
    # still a 24GB card); a different stated capacity is.
    wanted_capacity = {token for token in wanted if _CAPACITY_RE.fullmatch(token)}
    offered_capacity = {token for token in offered if _CAPACITY_RE.fullmatch(token)}
    if wanted_capacity and offered_capacity and not wanted_capacity & offered_capacity:
        return 0.0
    if not (wanted - wanted_capacity).issubset(offered):
        return 0.0
    if (
        any(code.startswith(("rtx", "gtx", "rx", "arc")) for code in wanted)
        and title_tokens & _COMPLETE_SYSTEM_WORDS
        and not query_tokens & _COMPLETE_SYSTEM_WORDS
    ):
        return 0.0

    coverage = len(query_tokens & title_tokens) / max(1, len(query_tokens))
    if query_norm in title_norm:
        coverage = 1.0
    if wanted:
        return round(0.65 + 0.35 * coverage, 4)
    return round(coverage, 4) if coverage >= 0.5 else 0.0
