"""Local LLM client supporting Ollama and LM Studio.

Every LLM feature in PriceWatch is an *enhancement*: matching, extraction and
query parsing all have deterministic fallbacks. So this client never raises on
an unreachable Ollama - it reports unavailability and callers degrade. That
keeps the scraper working on a machine with no GPU or no model pulled.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import itertools
import json
import time
from collections.abc import Iterator
from typing import Any

import httpx
from loguru import logger

from pricewatch.config import settings

_AVAILABILITY_TTL = 60.0
# A server that lists models but errors on every call (wrong model id, model
# not loaded) passes the health check. After this many failures in a row, stop
# calling that endpoint for a while so callers fall back instantly instead of
# paying for dozens of doomed requests per refresh.
_BREAKER_THRESHOLD = 3
_BREAKER_COOLDOWN = 300.0

# What the current call is for ("Burlex brochure, page 5/26"), set by callers
# around their LLM use and shown on the live activity panel.
llm_purpose: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "llm_purpose", default=None
)
_call_ids = itertools.count(1)


class OllamaClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = base_url.rstrip("/") if base_url else ""
        self._semaphore = asyncio.Semaphore(settings.llm_concurrency)
        self._available: bool | None = None
        self._checked_at = 0.0
        self._models: list[str] = []
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        # Usage counters for the activity panel (this process, since start).
        self._calls = 0
        self._failed = 0
        self._seconds = 0.0
        self._tokens_in = 0
        self._tokens_out = 0
        self._pending = 0  # inside _generate/embed: waiting for a slot or running
        self._active: dict[int, dict[str, Any]] = {}
        self._last: dict[str, Any] | None = None

    @contextlib.contextmanager
    def _track(self, kind: str, model: str, images: int = 0) -> Iterator[dict[str, Any]]:
        call_id = next(_call_ids)
        call = {
            "kind": kind,
            "model": model,
            "images": images,
            "purpose": llm_purpose.get(),
            "ok": False,
            "_t0": time.monotonic(),
        }
        self._active[call_id] = call
        try:
            yield call
        finally:
            del self._active[call_id]
            seconds = time.monotonic() - call["_t0"]
            self._calls += 1
            self._seconds += seconds
            self._failed += not call["ok"]
            self._last = {
                "kind": kind,
                "model": model,
                "purpose": call["purpose"],
                "seconds": round(seconds, 1),
                "ok": call["ok"],
            }

    def stats(self) -> dict[str, Any]:
        """Usage since start and the calls in flight, for the activity panel."""
        now = time.monotonic()
        return {
            "provider": self.provider,
            "model": settings.llm_model,
            "vision_model": settings.llm_vision_model or settings.llm_model,
            "available": self._available,
            "calls": self._calls,
            "failed": self._failed,
            "avg_seconds": round(self._seconds / self._calls, 1) if self._calls else None,
            "tokens_in": self._tokens_in,
            "tokens_out": self._tokens_out,
            "waiting": max(0, self._pending - len(self._active)),
            "active": [
                {k: v for k, v in c.items() if not k.startswith("_") and k != "ok"}
                | {"seconds": round(now - c["_t0"], 1)}
                for c in self._active.values()
            ],
            "last": self._last,
        }

    def _breaker_open(self, kind: str) -> bool:
        return time.monotonic() < self._open_until.get(kind, 0.0)

    def _record(self, kind: str, ok: bool) -> None:
        if ok:
            self._failures[kind] = 0
            return
        self._failures[kind] = self._failures.get(kind, 0) + 1
        if self._failures[kind] >= _BREAKER_THRESHOLD and not self._breaker_open(kind):
            self._open_until[kind] = time.monotonic() + _BREAKER_COOLDOWN
            logger.warning(
                "{} {} failed {} times in a row; using fallbacks for {:.0f}s",
                self.provider,
                kind,
                self._failures[kind],
                _BREAKER_COOLDOWN,
            )

    @property
    def provider(self) -> str:
        return settings.llm_provider

    @property
    def url(self) -> str:
        if self.base_url:
            return self.base_url
        return (
            settings.lm_studio_url.rstrip("/")
            if self.provider == "lm_studio"
            else settings.ollama_url.rstrip("/")
        )

    @property
    def headers(self) -> dict[str, str]:
        """Authorization for an OpenAI-compatible endpoint that requires it."""
        if self.provider == "lm_studio" and settings.lm_studio_api_key:
            return {"Authorization": f"Bearer {settings.lm_studio_api_key}"}
        return {}

    def reset(self) -> None:
        self._available = None
        self._checked_at = 0.0
        self._models = []
        self._failures = {}
        self._open_until = {}

    # -- availability ----------------------------------------------------
    async def available(self, force: bool = False) -> bool:
        """Cached health check so a dead Ollama costs one request per minute."""
        if not settings.llm_enabled:
            return False
        now = time.monotonic()
        if not force and self._available is not None and now - self._checked_at < _AVAILABILITY_TTL:
            return self._available
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                endpoint = "/v1/models" if self.provider == "lm_studio" else "/api/tags"
                resp = await client.get(f"{self.url}{endpoint}", headers=self.headers)
                resp.raise_for_status()
                rows = (
                    resp.json().get("data", [])
                    if self.provider == "lm_studio"
                    else resp.json().get("models", [])
                )
                self._models = [
                    m.get("id") or m.get("name") for m in rows if m.get("id") or m.get("name")
                ]
                self._available = True
        except Exception as exc:  # noqa: BLE001 - optional model failures fall back to rules
            if self._available is not False:
                logger.info(
                    "{} unavailable at {} ({}); using fallbacks", self.provider, self.url, exc
                )
            self._available = False
            self._models = []
        self._checked_at = now
        return self._available

    async def models(self) -> list[str]:
        await self.available()
        return self._models

    async def has_model(self, name: str) -> bool:
        models = await self.models()
        # Ollama reports "qwen3:8b"; accept a bare "qwen3" as a match too.
        return any(m == name or m.split(":")[0] == name.split(":")[0] for m in models)

    # -- generation ------------------------------------------------------
    async def generate_json(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any] | None:
        """Structured output via Ollama's JSON-schema mode.

        Returns None when the model is unavailable or the output is unusable, so
        callers must always have a fallback path.
        """
        return await self._generate(
            prompt,
            schema,
            images=[],
            system=system,
            model=model,
            temperature=temperature,
            max_tokens=2048,
        )

    async def generate_json_vision(
        self,
        prompt: str,
        schema: dict[str, Any],
        images: list[bytes],
        *,
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> dict[str, Any] | None:
        """`generate_json` with JPEG images attached, for a multimodal model.

        Uses `settings.llm_vision_model` when set, else the chat model. Returns
        None like `generate_json`; a text-only model usually errors, which trips
        the same breaker so a misconfigured install stops paying for it.
        """
        return await self._generate(
            prompt,
            schema,
            images=images,
            system=system,
            model=model or settings.llm_vision_model or None,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def _generate(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        images: list[bytes],
        system: str | None,
        model: str | None,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any] | None:
        if self._breaker_open("generate") or not await self.available():
            return None
        model = model or settings.llm_model
        encoded = [base64.b64encode(image).decode("ascii") for image in images]
        if self.provider == "lm_studio":
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            content: Any = prompt
            if encoded:
                content = [{"type": "text", "text": prompt}] + [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}
                    for data in encoded
                ]
            messages.append({"role": "user", "content": content})
            payload = {
                "model": model,
                "messages": messages,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "pricewatch_output", "strict": True, "schema": schema},
                },
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": False,
                # Same intent as Ollama's think=False below: short structured
                # extraction, no reasoning preamble. Servers without chat
                # templates ignore it.
                "chat_template_kwargs": {"enable_thinking": False},
            }
            endpoint = "/v1/chat/completions"
        else:
            payload = {
                "model": model,
                "prompt": prompt,
                "format": schema,
                "stream": False,
                "options": {"temperature": temperature, "num_ctx": 8192, "num_predict": max_tokens},
                "think": False,
            }
            if system:
                payload["system"] = system
            if encoded:
                payload["images"] = encoded
            endpoint = "/api/generate"

        deadline = settings.llm_vision_timeout_seconds if encoded else settings.llm_timeout_seconds
        self._pending += 1
        try:
            return await self._post_generate(endpoint, payload, model, encoded, deadline)
        finally:
            self._pending -= 1

    async def _post_generate(
        self,
        endpoint: str,
        payload: dict[str, Any],
        model: str,
        encoded: list[str],
        deadline: float,
    ) -> dict[str, Any] | None:
        async with self._semaphore:
            try:
                with self._track("vision" if encoded else "generate", model, len(encoded)) as call:
                    # httpx's timeout is per network step, so a server that trickles
                    # bytes can hold this slot forever; enforce a total deadline.
                    async with (
                        asyncio.timeout(deadline),
                        httpx.AsyncClient(timeout=deadline) as client,
                    ):
                        resp = await client.post(
                            f"{self.url}{endpoint}", json=payload, headers=self.headers
                        )
                        resp.raise_for_status()
                        data = resp.json()
                        body = (
                            data.get("choices", [{}])[0].get("message", {}).get("content", "")
                            if self.provider == "lm_studio"
                            else data.get("response", "")
                        )
                    self._count_tokens(data)
                    call["ok"] = True
            except Exception as exc:  # noqa: BLE001 - optional model failures fall back to rules
                self._record("generate", ok=False)
                detail = ""
                if isinstance(exc, httpx.HTTPStatusError):
                    detail = f" body={exc.response.text[:300]!r}"
                logger.warning("LLM generate failed ({}): {!r}{}", model, exc, detail)
                return None
        self._record("generate", ok=True)

        if not body:
            return None
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            # Some models wrap JSON in prose or fences despite format=schema.
            start, end = body.find("{"), body.rfind("}")
            if 0 <= start < end:
                try:
                    return json.loads(body[start : end + 1])
                except json.JSONDecodeError:
                    pass
            logger.warning("LLM returned unparseable JSON: {}", body[:200])
            return None

    async def embed(self, texts: list[str], model: str | None = None) -> list[list[float]] | None:
        """Batch embeddings. None means unavailable - caller uses the local fallback."""
        if not texts or self._breaker_open("embed") or not await self.available():
            return None
        model = model or settings.embed_model
        self._pending += 1
        try:
            return await self._post_embed(texts, model)
        finally:
            self._pending -= 1

    async def _post_embed(self, texts: list[str], model: str) -> list[list[float]] | None:
        async with self._semaphore:
            try:
                with self._track("embed", model) as call:
                    async with (
                        asyncio.timeout(settings.llm_timeout_seconds),
                        httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client,
                    ):
                        endpoint = (
                            "/v1/embeddings" if self.provider == "lm_studio" else "/api/embed"
                        )
                        resp = await client.post(
                            f"{self.url}{endpoint}",
                            json={"model": model, "input": texts},
                            headers=self.headers,
                        )
                        resp.raise_for_status()
                        data = resp.json()
                        if self.provider == "lm_studio":
                            vectors = [
                                row["embedding"]
                                for row in sorted(
                                    data.get("data", []), key=lambda row: row.get("index", 0)
                                )
                            ]
                        else:
                            vectors = data.get("embeddings")
                    self._count_tokens(data)
                    call["ok"] = True
            except Exception as exc:  # noqa: BLE001 - optional model failures fall back to rules
                self._record("embed", ok=False)
                logger.warning("Embedding failed ({}): {!r}", model, exc)
                return None
        self._record("embed", ok=True)
        return vectors

    def _count_tokens(self, data: Any) -> None:
        """Token usage: LM Studio's OpenAI-style `usage`, Ollama's eval counts."""
        if not isinstance(data, dict):
            return
        usage = data.get("usage") or {}
        self._tokens_in += int(usage.get("prompt_tokens") or data.get("prompt_eval_count") or 0)
        self._tokens_out += int(usage.get("completion_tokens") or data.get("eval_count") or 0)

    async def pull(self, model: str) -> bool:
        """Pull a model (used by `pricewatch llm setup`)."""
        if self.provider != "ollama":
            logger.error("Models must be downloaded and loaded from the LM Studio UI")
            return False
        try:
            async with (
                httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as client,
                client.stream(
                    "POST", f"{self.url}/api/pull", json={"model": model, "stream": True}
                ) as resp,
            ):
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    status = json.loads(line).get("status", "")
                    if status:
                        logger.info("pull {}: {}", model, status)
            return True
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            logger.error("Failed to pull {}: {}", model, exc)
            return False


llm = OllamaClient()
