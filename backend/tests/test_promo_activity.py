"""The live activity panel's data: store runs, brochure reading and AI usage."""

from __future__ import annotations

import pricewatch.promos.brochure_extract as bx
from pricewatch.llm.client import llm, llm_purpose
from pricewatch.promos.activity import Activity


def test_refresh_tracks_each_store_from_queued_to_done() -> None:
    act = Activity()
    act.refresh_started(
        ["promo_lidl", "promo_metro"], {"promo_lidl": "Lidl", "promo_metro": "METRO"}
    )
    snap = act.snapshot()
    assert snap["active"] and snap["done"] == 0
    assert [s["state"] for s in snap["sources"]] == ["queued", "queued"]

    act.source_started("promo_metro", "METRO", "manual")
    snap = act.snapshot()
    assert snap["sources"][0]["name"] == "METRO" and snap["sources"][0]["state"] == "running"
    assert snap["sources"][0]["seconds"] is not None

    act.source_finished(
        "promo_metro",
        {
            "status": "ok",
            "promotions": {"found": 638},
            "brochures": {"found": 14},
            "requests": 22,
            "errors": [],
        },
    )
    act.source_started("promo_lidl", "Lidl", "manual")
    act.source_finished(
        "promo_lidl",
        {
            "status": "blocked",
            "promotions": {"found": 0},
            "brochures": {"found": 0},
            "errors": ["blocked: 403"],
        },
    )
    act.refresh_finished()
    snap = act.snapshot()
    assert snap["done"] == 2 and not snap["active"]
    metro = next(s for s in snap["sources"] if s["slug"] == "promo_metro")
    assert (metro["status"], metro["promotions"], metro["brochures"]) == ("ok", 638, 14)
    texts = [e["text"] for e in snap["events"]]
    assert texts[0] == "Stores done: 638 offers from 2 stores, 1 failed"
    assert "METRO: 638 offers, 14 brochures" in texts and "Lidl: blocked (blocked: 403)" in texts


def test_scheduled_run_outside_a_refresh_still_shows() -> None:
    act = Activity()
    act.source_started("promo_burlex", "Burlex", "schedule")
    snap = act.snapshot()
    assert snap["active"] and snap["refresh"] is None
    assert snap["sources"][0]["trigger"] == "schedule"


def test_brochure_progress_and_summary() -> None:
    act = Activity()
    act.brochures_queued(2)
    act.brochure_started(7, "Burlex", "Burlex: Брошура 05.11", "vision")
    act.brochure_page(5, 26, 31)
    snap = act.snapshot()
    assert snap["active"] and snap["brochure_queue"] == 2
    assert (snap["brochure"]["page"], snap["brochure"]["pages"], snap["brochure"]["items"]) == (
        5,
        26,
        31,
    )
    act.brochure_finished({"items": 140, "pages": 26})
    snap = act.snapshot()
    assert snap["brochure"] is None and snap["brochure_queue"] == 1
    assert (
        snap["events"][0]["text"] == "Burlex: Брошура 05.11: 140 products from 26 pages (AI vision)"
    )


def test_llm_stats_count_calls_and_show_what_is_running() -> None:
    before = llm.stats()
    token = llm_purpose.set("Burlex brochure, page 3/26")
    try:
        with llm._track("vision", "qwen3-vl-8b", images=1) as call:
            [active] = llm.stats()["active"]
            assert active["purpose"] == "Burlex brochure, page 3/26"
            assert active["kind"] == "vision" and active["model"] == "qwen3-vl-8b"
            call["ok"] = True
        with llm._track("generate", "qwen3-vl-8b"):
            pass  # left not ok: a failure
    finally:
        llm_purpose.reset(token)
    after = llm.stats()
    assert after["calls"] == before["calls"] + 2
    assert after["failed"] == before["failed"] + 1
    assert after["active"] == [] and after["last"]["kind"] == "generate"


async def test_a_second_sweep_does_not_start_while_one_runs(monkeypatch) -> None:
    monkeypatch.setattr(bx.settings, "brochure_extract_enabled", True)
    async with bx._sweep_lock:
        assert await bx.extract_pending() == {"skipped": "already running"}


def test_chain_run_status_reflects_what_was_collected():
    from pricewatch.core.enums import RunStatus
    from pricewatch.promos.service import chain_run_status

    assert chain_run_status(False, [], True) is RunStatus.OK
    assert chain_run_status(False, [], False) is RunStatus.DEGRADED
    assert chain_run_status(True, [], True) is RunStatus.DEGRADED
    assert chain_run_status(False, ["timed out"], True) is RunStatus.DEGRADED
    assert chain_run_status(False, ["Blocked by site"], False) is RunStatus.BLOCKED
    assert chain_run_status(False, ["HTTP 500"], False) is RunStatus.ERROR
