"""Currency normalisation.

Every price is stored in its original currency *and* normalised to EUR so that
charts and cross-source comparisons are always apples-to-apples.

BGN is pegged to EUR at a fixed statutory rate, so that conversion never needs a
network call. Everything else uses the free Frankfurter/ECB endpoint with a
24h on-disk cache. Missing rates leave normalized prices unavailable.
"""

from __future__ import annotations

import json
import time
from decimal import Decimal, InvalidOperation

import httpx
from loguru import logger

from pricewatch.config import settings

# Irrevocably fixed conversion rate (BGN per 1 EUR).
BGN_PER_EUR = Decimal("1.95583")

_CACHE_TTL = 24 * 3600
_SYMBOLS = {
    "€": "EUR",
    "$": "USD",
    "£": "GBP",
    "лв": "BGN",
    "лв.": "BGN",
    "lv": "BGN",
    "bgn": "BGN",
    "eur": "EUR",
    "usd": "USD",
    "gbp": "GBP",
}


def _cache_path():
    return settings.data_dir / "fx_rates.json"


def _load_cache(*, allow_stale: bool = False) -> dict[str, Decimal] | None:
    path = _cache_path()
    if not path.exists():
        return None
    try:
        blob = json.loads(path.read_text())
        if not allow_stale and time.time() - blob["fetched_at"] > _CACHE_TTL:
            return None
        return {k: Decimal(str(v)) for k, v in blob["rates"].items()}
    except (json.JSONDecodeError, KeyError, InvalidOperation, OSError):
        return None


def _save_cache(rates: dict[str, Decimal]) -> None:
    try:
        _cache_path().write_text(
            json.dumps({"fetched_at": time.time(), "rates": {k: str(v) for k, v in rates.items()}})
        )
    except OSError as exc:  # pragma: no cover - disk issues only
        logger.warning("Could not persist FX cache: {}", exc)


_last_attempt = 0.0
_memory_rates: dict[str, Decimal] = {}


def get_rates() -> dict[str, Decimal]:
    """Use observed rates, never guessed floating-currency conversions."""
    global _last_attempt, _memory_rates
    fixed = {"EUR": Decimal("1"), "BGN": BGN_PER_EUR}
    if cached := _load_cache():
        return {**cached, **fixed}
    if time.monotonic() - _last_attempt < 60:
        return {**_memory_rates, **fixed}
    _last_attempt = time.monotonic()
    rates = {**(_load_cache(allow_stale=True) or {}), **fixed}
    try:
        resp = httpx.get("https://api.frankfurter.dev/v1/latest?base=EUR", timeout=5)
        resp.raise_for_status()
        fetched = {code: Decimal(str(value)) for code, value in resp.json()["rates"].items()}
        if not fetched or any(not rate.is_finite() or rate <= 0 for rate in fetched.values()):
            raise ValueError("Invalid exchange-rate response")
        rates = {**fetched, **fixed}
        _save_cache(rates)
    except (
        httpx.HTTPError,
        OSError,
        ArithmeticError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        logger.debug("FX fetch failed; retaining last-known rates: {}", exc)
    _memory_rates = rates
    return rates


def normalize_currency(raw: str | None) -> str:
    """Map a scraped currency token ('лв.', '€', 'usd') to an ISO code."""
    if not raw:
        return "EUR"
    token = raw.strip().lower()
    if token in _SYMBOLS:
        return _SYMBOLS[token]
    upper = raw.strip().upper()
    if len(upper) == 3 and upper.isalpha():
        return upper
    for symbol, code in _SYMBOLS.items():
        if symbol in token:
            return code
    return "XXX"


def to_eur(amount: Decimal | float | int | None, currency: str | None) -> Decimal | None:
    """Convert `amount` in `currency` to EUR, rounded to cents."""
    if amount is None:
        return None
    value = Decimal(str(amount))
    code = normalize_currency(currency)
    if code == "EUR":
        return value.quantize(Decimal("0.01"))
    # The lev's statutory peg is immutable; avoid a network/cache lookup for
    # the most common conversion in Bulgarian source data.
    if code == "BGN":
        return (value / BGN_PER_EUR).quantize(Decimal("0.01"))
    rate = get_rates().get(code)
    if rate is None or rate == 0:
        logger.warning("No FX rate for {}; normalized price unavailable", code)
        return None
    return (value / rate).quantize(Decimal("0.01"))


def format_money(value: float | None, currency: str = "EUR") -> str:
    """'85 000 €' for big amounts, '12.99 €' for small ones. The thousands
    separator is a no-break space so a price never wraps mid-number."""
    if value is None:
        return "-"
    symbol = {"EUR": "€", "BGN": "лв.", "USD": "$", "GBP": "£"}.get(currency, currency)
    nbsp = " "
    formatted = (f"{value:,.0f}" if abs(value) >= 1000 else f"{value:,.2f}").replace(",", nbsp)
    return f"{formatted}{nbsp}{symbol}"
