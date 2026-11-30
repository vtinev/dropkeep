"""A model server that errors on every call must stop being called."""

import httpx

from pricewatch.llm.client import OllamaClient


async def test_breaker_stops_calls_after_repeated_failures(monkeypatch) -> None:
    client = OllamaClient("http://llm.invalid")
    calls = 0

    async def available(force: bool = False) -> bool:
        return True

    async def post(self, url, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(400, request=httpx.Request("POST", url))

    monkeypatch.setattr(client, "available", available)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    for _ in range(10):
        assert await client.generate_json("x", {"type": "object"}) is None
    assert calls == 3  # tripped after three, the other seven never left the process

    # Embeddings have their own breaker: a missing embed model must not
    # disable chat, and vice versa.
    assert await client.embed(["a"]) is None
    assert calls == 4

    client.reset()
    await client.generate_json("x", {"type": "object"})
    assert calls == 5
