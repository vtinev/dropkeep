"""Cross-source product matching and repost detection.

Matching is what turns "eMAG has this phone" and "Technopolis has this phone"
into one product with one price chart. It runs cheapest-signal-first:

  1. Exact normalised-title match          -> merge, no LLM
  2. Shared model codes + close price      -> merge, no LLM
  3. Embedding neighbours                  -> LLM adjudicates the grey zone
  4. Nothing close                         -> new product

The LLM is only consulted for genuinely ambiguous pairs, which keeps a full
crawl from turning into thousands of GPU calls.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from loguru import logger
from rapidfuzz import fuzz
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.core.enums import MatchStatus, MatchVerdict
from pricewatch.core.models import Listing, MatchCandidate, Offer, Product
from pricewatch.core.text import extract_model_codes, normalize
from pricewatch.llm.client import llm
from pricewatch.llm.embeddings import cosine, embed_one, top_k

AUTO_MERGE = 0.92
REVIEW_FLOOR = 0.70
LLM_ZONE = (0.75, AUTO_MERGE)
# Two offers whose prices differ by more than this ratio are almost never the
# same product - typically an accessory matched against the device itself.
MAX_PRICE_RATIO = 6.0

_MATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["same", "variant", "different"]},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "confidence", "reason"],
}

_MATCH_SYSTEM = (
    "You compare two e-commerce product titles and decide whether they are the "
    "same purchasable product. Titles may be in Bulgarian, English, or a mix, and "
    "may be transliterated. Answer 'same' only if a buyer would consider them "
    "interchangeable (same model, same capacity/size/colour where those matter). "
    "Answer 'variant' if it is the same model line but a different configuration "
    "(different storage, colour, size). Answer 'different' otherwise. An "
    "accessory for a device is always 'different' from the device."
)


@dataclass
class MatchResult:
    product_id: int | None
    score: float
    method: str  # exact | model_code | embedding | llm | new | review
    created: bool = False


def _price_incompatible(a: float | None, b: float | None) -> bool:
    if not a or not b or a <= 0 or b <= 0:
        return False
    return max(a, b) / min(a, b) > MAX_PRICE_RATIO


def lexical_score(a: str, b: str) -> float:
    """0..1 blend of token-set and partial ratio over normalised titles."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    token = fuzz.token_set_ratio(na, nb) / 100.0
    partial = fuzz.partial_ratio(na, nb) / 100.0
    return max(token, 0.6 * token + 0.4 * partial)


def model_code_overlap(a: str, b: str) -> float:
    ca, cb = extract_model_codes(a), extract_model_codes(b)
    if not ca or not cb:
        return 0.0
    return len(ca & cb) / min(len(ca), len(cb))


async def _llm_judge(title_a: str, title_b: str) -> tuple[MatchVerdict, float, str] | None:
    prompt = (
        f"Product A: {title_a}\nProduct B: {title_b}\n\n"
        "Are A and B the same purchasable product?"
    )
    out = await llm.generate_json(prompt, _MATCH_SCHEMA, system=_MATCH_SYSTEM)
    if not out:
        return None
    try:
        verdict = MatchVerdict(str(out.get("verdict", "different")).lower())
    except ValueError:
        return None
    confidence = float(out.get("confidence", 0.5) or 0.5)
    return verdict, min(max(confidence, 0.0), 1.0), str(out.get("reason", ""))[:500]


async def _candidate_products(
    session: AsyncSession, offer: Offer, limit: int = 200
) -> list[Product]:
    """Narrow the field before scoring: same brand, or a shared model code, or
    (as a backstop) the most recently touched products."""
    codes = extract_model_codes(offer.title)
    clauses = []
    if offer.product_id:
        clauses.append(Product.id == offer.product_id)
    for code in list(codes)[:6]:
        clauses.append(Product.normalized_title.contains(code))
    words = [w for w in normalize(offer.title).split() if len(w) > 3][:4]
    for word in words:
        clauses.append(Product.normalized_title.contains(word))

    if clauses:
        stmt = sa.select(Product).where(sa.or_(*clauses)).limit(limit)
        rows = list((await session.execute(stmt)).scalars())
        if rows:
            return rows
    stmt = sa.select(Product).order_by(Product.updated_at.desc()).limit(limit)
    return list((await session.execute(stmt)).scalars())


async def match_offer(
    session: AsyncSession, offer: Offer, *, use_llm: bool = True
) -> MatchResult:
    """Attach `offer` to a canonical product, creating one if needed."""
    if offer.embedding is None:
        offer.embedding = await embed_one(offer.title)
    if not offer.normalized_title:
        offer.normalized_title = normalize(offer.title)

    candidates = await _candidate_products(session, offer)
    if not candidates:
        return await _create_product(session, offer)

    scored: list[tuple[Product, float]] = []
    for product in candidates:
        if _price_incompatible(offer.current_price_eur, _product_price_hint(product)):
            continue
        lex = lexical_score(offer.title, product.title)
        code = model_code_overlap(offer.title, product.title)
        emb = cosine(offer.embedding, product.embedding) if product.embedding else 0.0
        # Model codes are the strongest single signal; embeddings resolve
        # wording differences; lexical catches the easy cases.
        score = max(lex, emb, 0.5 * lex + 0.5 * emb)
        if code >= 0.5:
            score = max(score, 0.75 + 0.25 * code)
        scored.append((product, score))

    if not scored:
        return await _create_product(session, offer)

    scored.sort(key=lambda pair: pair[1], reverse=True)
    best, best_score = scored[0]

    if normalize(offer.title) == best.normalized_title:
        offer.product_id = best.id
        return MatchResult(best.id, 1.0, "exact")

    if best_score >= AUTO_MERGE:
        offer.product_id = best.id
        return MatchResult(best.id, best_score, "embedding")

    if use_llm and LLM_ZONE[0] <= best_score < LLM_ZONE[1]:
        judged = await _llm_judge(offer.title, best.title)
        if judged:
            verdict, confidence, reason = judged
            if verdict is MatchVerdict.SAME and confidence >= 0.7:
                offer.product_id = best.id
                return MatchResult(best.id, best_score, "llm")
            if verdict is MatchVerdict.VARIANT:
                # Same line, different configuration: a separate product, but
                # worth recording so the UI can offer to link them.
                await _queue_review(session, offer, best, best_score, verdict, reason)
                return await _create_product(session, offer)
            return await _create_product(session, offer)

    if best_score >= REVIEW_FLOOR:
        await _queue_review(session, offer, best, best_score, None, "similarity below auto-merge")
        # Keep the offer usable while a human decides. Approval later moves it
        # from this standalone placeholder onto `best`; rejection simply keeps
        # the standalone product.
        created = await _create_product(session, offer)
        return MatchResult(created.product_id, best_score, "review", created=True)

    return await _create_product(session, offer)


def _product_price_hint(product: Product) -> float | None:
    return (product.attrs or {}).get("price_hint_eur")


async def _create_product(session: AsyncSession, offer: Offer) -> MatchResult:
    product = Product(
        title=offer.title,
        normalized_title=normalize(offer.title),
        image_url=offer.image_url,
        embedding=offer.embedding,
        attrs={"price_hint_eur": offer.current_price_eur} if offer.current_price_eur else {},
    )
    session.add(product)
    await session.flush()
    offer.product_id = product.id
    return MatchResult(product.id, 1.0, "new", created=True)


async def _queue_review(
    session: AsyncSession,
    offer: Offer,
    product: Product,
    score: float,
    verdict: MatchVerdict | None,
    reason: str,
) -> None:
    exists = (
        await session.execute(
            sa.select(MatchCandidate.id).where(
                MatchCandidate.offer_id == offer.id, MatchCandidate.product_id == product.id
            )
        )
    ).scalar_one_or_none()
    if exists:
        return
    session.add(
        MatchCandidate(
            offer_id=offer.id,
            product_id=product.id,
            similarity=round(score, 4),
            verdict=verdict.value if verdict else None,
            reason=reason,
            status=MatchStatus.PENDING.value,
        )
    )


async def match_pending_offers(session: AsyncSession, limit: int = 200) -> int:
    """Attach any offers that have no product yet."""
    offers = list(
        (
            await session.execute(
                sa.select(Offer).where(Offer.product_id.is_(None)).limit(limit)
            )
        ).scalars()
    )
    for offer in offers:
        try:
            await match_offer(session, offer)
        except Exception:
            logger.exception("Matching failed for offer {}", offer.id)
    await session.flush()
    return len(offers)


# --------------------------------------------------------------------------
# Repost / duplicate detection for classifieds
# --------------------------------------------------------------------------
REPOST_THRESHOLD = 0.90


async def detect_repost(session: AsyncSession, listing: Listing) -> int | None:
    """Return the id of an earlier listing this one is a repost of.

    Sellers routinely delete and re-post an ad to bump it up the results, which
    would otherwise fire a "new listing" alert every few days.
    """
    if listing.embedding is None:
        listing.embedding = await embed_one(f"{listing.title} {listing.description or ''}"[:2000])

    conditions = [
        Listing.id != listing.id,
        Listing.source_id == listing.source_id,
        Listing.duplicate_of_id.is_(None),
    ]
    if listing.seller:
        conditions.append(Listing.seller == listing.seller)
    if listing.price_eur:
        # A repost keeps roughly the same asking price.
        conditions.append(
            sa.and_(
                Listing.price_eur >= listing.price_eur * 0.85,
                Listing.price_eur <= listing.price_eur * 1.15,
            )
        )
    elif not listing.seller:
        return None  # too little to go on; do not guess

    rows = list(
        (
            await session.execute(
                sa.select(Listing.id, Listing.embedding, Listing.title)
                .where(*conditions)
                .order_by(Listing.first_seen_at.desc())
                .limit(200)
            )
        ).all()
    )
    if not rows:
        return None

    neighbours = top_k(
        listing.embedding, [(r.id, r.embedding) for r in rows], k=3, threshold=REPOST_THRESHOLD
    )
    if neighbours:
        return neighbours[0][0]

    titles = {r.id: r.title for r in rows}
    for other_id, title in titles.items():
        if lexical_score(listing.title, title) >= 0.95:
            return other_id
    return None


async def mark_reposts(session: AsyncSession, listings: list[Listing]) -> int:
    marked = 0
    for listing in listings:
        try:
            original = await detect_repost(session, listing)
        except Exception:
            logger.exception("Repost detection failed for listing {}", listing.id)
            continue
        if original:
            listing.duplicate_of_id = original
            marked += 1
    await session.flush()
    return marked
