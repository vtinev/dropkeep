"""Local LLM client supporting Ollama and LM Studio.

Every LLM feature in PriceWatch is an *enhancement*: matching, extraction and
query parsing all have deterministic fallbacks. So this client never raises on
an unreachable Ollama - it reports unavailability and callers degrade. That
keeps the scraper working on a machine with no GPU or no model pulled.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
from loguru import logger

from pricewatch.config import settings

_AVAILABILITY_TTL = 60.0


class OllamaClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = base_url.rstrip("/") if base_url else ""
        self._semaphore = asyncio.Semaphore(settings.llm_concurrency)
        self._available: bool | None = None
        self._checked_at = 0.0
        self._models: list[str] = []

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
                rows = resp.json().get("data", []) if self.provider == "lm_studio" else resp.json().get("models", [])
                self._models = [m.get("id") or m.get("name") for m in rows if m.get("id") or m.get("name")]
                self._available = True
        except Exception as exc:
            if self._available is not False:
                logger.info("{} unavailable at {} ({}); using fallbacks", self.provider, self.url, exc)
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
        if not await self.available():
            return None
        model = model or settings.llm_model
        if self.provider == "lm_studio":
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})
            payload = {
                "model": model,
                "messages": messages,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "pricewatch_output", "strict": True, "schema": schema},
                },
                "temperature": temperature,
                "max_tokens": 2048,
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
                "options": {"temperature": temperature, "num_ctx": 8192},
                "think": False,
            }
            if system:
                payload["system"] = system
            endpoint = "/api/generate"

        async with self._semaphore:
            try:
                async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
                    resp = await client.post(f"{self.url}{endpoint}", json=payload, headers=self.headers)
                    resp.raise_for_status()
                    data = resp.json()
                    body = (
                        data.get("choices", [{}])[0].get("message", {}).get("content", "")
                        if self.provider == "lm_studio"
                        else data.get("response", "")
                    )
            except Exception as exc:
                logger.warning("LLM generate failed ({}): {}", model, exc)
                return None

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
        if not texts or not await self.available():
            return None
        model = model or settings.embed_model
        async with self._semaphore:
            try:
                async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
                    endpoint = "/v1/embeddings" if self.provider == "lm_studio" else "/api/embed"
                    resp = await client.post(f"{self.url}{endpoint}", json={"model": model, "input": texts}, headers=self.headers)
                    resp.raise_for_status()
                    data = resp.json()
                    if self.provider == "lm_studio":
                        return [row["embedding"] for row in sorted(data.get("data", []), key=lambda row: row.get("index", 0))]
                    return data.get("embeddings")
            except Exception as exc:
                logger.warning("Embedding failed ({}): {}", model, exc)
                return None

    async def pull(self, model: str) -> bool:
        """Pull a model (used by `pricewatch llm setup`)."""
        if self.provider != "ollama":
            logger.error("Models must be downloaded and loaded from the LM Studio UI")
            return False
        try:
            async with httpx.AsyncClient(timeout=None) as client, client.stream(
                "POST", f"{self.url}/api/pull", json={"model": model, "stream": True}
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    status = json.loads(line).get("status", "")
                    if status:
                        logger.info("pull {}: {}", model, status)
            return True
        except Exception as exc:
            logger.error("Failed to pull {}: {}", model, exc)
            return False


llm = OllamaClient()
