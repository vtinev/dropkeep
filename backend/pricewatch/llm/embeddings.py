"""Embeddings with a deterministic offline fallback.

Vectors come either from Ollama (bge-m3) or, when Ollama is unavailable, from a
local hashed character-n-gram vectoriser. The two are not comparable, so each
stored blob carries a tag identifying its producer and similarity search only
compares like with like.

Storage is raw float32 bytes rather than pgvector: at single-user scale a numpy
scan over tens of thousands of rows is sub-millisecond, and it keeps the app
running on SQLite with no extension.
"""

from __future__ import annotations

import hashlib
import struct

import numpy as np
from loguru import logger

from pricewatch.config import settings
from pricewatch.core.text import normalize
from pricewatch.llm.client import llm

_MAGIC = b"PWE1"
_HEADER = struct.Struct("<4s8sI")  # magic, model tag, dim
_FALLBACK_TAG = "local-hash"


def _tag_bytes(tag: str) -> bytes:
    return hashlib.sha256(tag.encode()).digest()[:8]


def pack(vector: np.ndarray, tag: str) -> bytes:
    vec = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec = vec / norm
    return _HEADER.pack(_MAGIC, _tag_bytes(tag), vec.size) + vec.tobytes()


def unpack(blob: bytes | None) -> tuple[bytes, np.ndarray] | None:
    """Returns (model_tag, unit-normalised vector), or None if unreadable."""
    if not blob or len(blob) < _HEADER.size:
        return None
    magic, tag, dim = _HEADER.unpack(blob[: _HEADER.size])
    if magic != _MAGIC:
        return None
    body = blob[_HEADER.size :]
    if len(body) != dim * 4:
        return None
    return tag, np.frombuffer(body, dtype=np.float32)


# --------------------------------------------------------------------------
# Local fallback vectoriser
# --------------------------------------------------------------------------
def _hash_vector(text: str, dim: int) -> np.ndarray:
    """Hashed 3/4-gram + word vector.

    Character n-grams make this robust to the typos, spacing and word-order
    noise that classifieds titles are full of, and they work identically for
    transliterated Bulgarian and English.
    """
    vec = np.zeros(dim, dtype=np.float32)
    norm_text = normalize(text)
    if not norm_text:
        return vec
    padded = f" {norm_text} "
    features: list[str] = norm_text.split()
    for n in (3, 4):
        features.extend(padded[i : i + n] for i in range(len(padded) - n + 1))
    for feature in features:
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if digest[4] & 1 else -1.0
        # Whole words carry more identity than character n-grams.
        vec[idx] += sign * (2.0 if " " not in feature and feature in norm_text.split() else 1.0)
    return vec


async def embed_texts(texts: list[str]) -> tuple[list[bytes], str]:
    """Embed a batch. Returns (packed blobs, tag used)."""
    if not texts:
        return [], _FALLBACK_TAG
    prepared = [normalize(t) or (t or "")[:512] for t in texts]

    vectors = await llm.embed(prepared)
    if vectors and len(vectors) == len(texts):
        tag = settings.embed_model
        return [pack(np.asarray(v, dtype=np.float32), tag) for v in vectors], tag

    dim = settings.embedding_dim
    return [pack(_hash_vector(t, dim), _FALLBACK_TAG) for t in prepared], _FALLBACK_TAG


async def embed_one(text: str) -> bytes:
    blobs, _ = await embed_texts([text])
    return blobs[0]


# --------------------------------------------------------------------------
# Similarity
# --------------------------------------------------------------------------
def cosine(a: bytes | None, b: bytes | None) -> float:
    left, right = unpack(a), unpack(b)
    if not left or not right or left[0] != right[0] or left[1].size != right[1].size:
        return 0.0
    return float(np.dot(left[1], right[1]))


def top_k(
    query: bytes | None, candidates: list[tuple[int, bytes | None]], k: int = 10, threshold: float = 0.0
) -> list[tuple[int, float]]:
    """Brute-force nearest neighbours over (id, blob) pairs."""
    parsed = unpack(query)
    if not parsed:
        return []
    q_tag, q_vec = parsed

    ids: list[int] = []
    rows: list[np.ndarray] = []
    for cid, blob in candidates:
        other = unpack(blob)
        if not other or other[0] != q_tag or other[1].size != q_vec.size:
            continue
        ids.append(cid)
        rows.append(other[1])
    if not rows:
        return []

    matrix = np.vstack(rows)
    scores = matrix @ q_vec
    order = np.argsort(-scores)[:k]
    return [(ids[i], float(scores[i])) for i in order if scores[i] >= threshold]


async def describe_backend() -> dict[str, object]:
    """Surfaced in the UI so it is obvious whether the good embeddings are on."""
    ok = await llm.available()
    has_model = await llm.has_model(settings.embed_model) if ok else False
    return {
        "available": ok,
        "ollama_available": ok,
        "embed_model": settings.embed_model if has_model else _FALLBACK_TAG,
        "using_fallback": not (ok and has_model),
        "installed_models": await llm.models() if ok else [],
    }


def warn_if_fallback(tag: str) -> None:
    if tag == _FALLBACK_TAG:
        logger.debug("Using local hashed embeddings; install Ollama + bge-m3 for semantic matching")
