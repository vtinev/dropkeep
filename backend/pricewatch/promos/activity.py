"""What the promotions machinery is doing right now, for the live panel on the
Promotions page.

Store refreshes (manual or scheduled), brochure reading and the LLM client all
report here; `GET /promotions/activity` returns `snapshot()`. It lives in
memory only: it describes the current process's work and is empty after a
restart, which is all a progress view needs.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MAX_EVENTS = 40


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class SourceRun:
    slug: str
    name: str
    state: str = "queued"  # queued | running | done
    trigger: str = "manual"
    started_at: str | None = None
    finished_at: str | None = None
    status: str | None = None  # ok | degraded | blocked | error | skipped
    promotions: int | None = None
    brochures: int | None = None
    requests: int | None = None
    error: str | None = None
    _t0: float = field(default=0.0, repr=False)

    def as_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in self.__dict__.items() if not k.startswith("_")}
        out["seconds"] = round(time.monotonic() - self._t0, 1) if self.state == "running" else None
        return out


@dataclass
class BrochureRead:
    brochure_id: int
    chain: str
    title: str
    reader: str  # vision | text
    page: int = 0
    pages: int | None = None
    items: int = 0
    started_at: str = field(default_factory=_now)
    _t0: float = field(default_factory=time.monotonic, repr=False)

    def as_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in self.__dict__.items() if not k.startswith("_")}
        out["seconds"] = round(time.monotonic() - self._t0, 1)
        return out


class Activity:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.refresh: dict[str, Any] | None = None
        self.sources: dict[str, SourceRun] = {}
        self.brochure: BrochureRead | None = None
        self.brochure_queue = 0
        self.events: deque[dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self._ai_baseline = 0

    # -------------------------------------------------------------- events
    def event(self, text: str, tone: str = "info") -> None:
        self.events.appendleft({"at": _now(), "text": text, "tone": tone})

    # ------------------------------------------------------------- refresh
    def refresh_started(self, slugs: list[str], names: dict[str, str]) -> None:
        from pricewatch.llm.client import llm

        self.refresh = {"started_at": _now(), "finished_at": None, "total": len(slugs)}
        self.sources = {s: SourceRun(slug=s, name=names.get(s, s)) for s in slugs}
        self._ai_baseline = llm.stats()["calls"]
        self.event(f"Refresh started: checking {len(slugs)} stores")

    def refresh_finished(self) -> None:
        if self.refresh is None:
            return
        self.refresh["finished_at"] = _now()
        runs = list(self.sources.values())
        failed = sum(r.status in ("error", "blocked") for r in runs)
        offers = sum(r.promotions or 0 for r in runs)
        tone = "warn" if failed else "ok"
        self.event(f"Stores done: {offers} offers from {len(runs)} stores, {failed} failed", tone)

    # --------------------------------------------------------- source runs
    def source_started(self, slug: str, name: str, trigger: str) -> None:
        run = self.sources.get(slug)
        if run is None or run.state == "done":
            run = SourceRun(slug=slug, name=name)
            self.sources[slug] = run
        run.name, run.trigger, run.state = name, trigger, "running"
        run.started_at, run._t0 = _now(), time.monotonic()

    def source_finished(self, slug: str, result: dict[str, Any]) -> None:
        run = self.sources.get(slug)
        if run is None:
            return
        run.state, run.finished_at = "done", _now()
        if "skipped" in result or "error" in result:
            run.status = "skipped" if "skipped" in result else "error"
            run.error = str(result.get("skipped") or result.get("error"))
        else:
            run.status = result.get("status")
            run.promotions = (result.get("promotions") or {}).get("found")
            run.brochures = (result.get("brochures") or {}).get("found")
            run.requests = result.get("requests")
            errors = result.get("errors") or []
            run.error = errors[0] if errors else None
        if run.status in ("ok", "degraded"):
            tone = "ok" if run.status == "ok" else "warn"
            self.event(
                f"{run.name}: {run.promotions or 0} offers, {run.brochures or 0} brochures", tone
            )
        else:
            self.event(f"{run.name}: {run.status}{f' ({run.error})' if run.error else ''}", "warn")

    # ----------------------------------------------------------- brochures
    def brochures_queued(self, count: int) -> None:
        self.brochure_queue = count
        if count:
            self.event(f"Reading {count} new brochure{'s' if count != 1 else ''}")

    def brochure_started(self, brochure_id: int, chain: str, title: str, reader: str) -> None:
        self.brochure = BrochureRead(brochure_id, chain, title, reader)

    def brochure_page(self, page: int, pages: int | None, items: int) -> None:
        if self.brochure is not None:
            self.brochure.page, self.brochure.pages, self.brochure.items = page, pages, items

    def brochure_finished(self, result: dict[str, Any]) -> None:
        read, self.brochure = self.brochure, None
        self.brochure_queue = max(0, self.brochure_queue - 1)
        if read is None:
            return
        how = "AI vision" if read.reader == "vision" else "PDF text"
        if result.get("error"):
            self.event(f"{read.title}: brochure read failed ({result['error']})", "warn")
        else:
            self.event(
                f"{read.title}: {result.get('items', 0)} products from {result.get('pages') or '?'} pages ({how})",
                "ok",
            )

    # ------------------------------------------------------------ snapshot
    def snapshot(self) -> dict[str, Any]:
        from pricewatch.llm.client import llm

        runs = [r.as_dict() for r in self.sources.values()]
        order = {"running": 0, "queued": 1, "done": 2}
        runs.sort(key=lambda r: (order[r["state"]], r["name"].lower()))
        ai = llm.stats()
        ai["calls_this_refresh"] = max(0, ai["calls"] - self._ai_baseline) if self.refresh else None
        running = any(r["state"] == "running" for r in runs)
        stores_busy = bool(self.refresh and not self.refresh["finished_at"])
        return {
            "active": running or stores_busy or self.brochure is not None or bool(ai["active"]),
            "refresh": dict(self.refresh) if self.refresh else None,
            "done": sum(r["state"] == "done" for r in runs),
            "sources": runs,
            "brochure": self.brochure.as_dict() if self.brochure else None,
            "brochure_queue": self.brochure_queue,
            "ai": ai,
            "events": list(self.events)[:12],
        }


activity = Activity()
