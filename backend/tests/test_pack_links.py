"""Source packs added from a link: resolving links, listing repos, refresh and update checks."""

from __future__ import annotations

import json

import httpx
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from dropkeep.adapters import base
from dropkeep.api.routers import packs as router
from dropkeep.core.models import Base, InstalledPack, Source
from dropkeep.packs import remote, service
from dropkeep.packs.schema import SourcePack

URL = "https://raw.githubusercontent.com/someone/packs/main/packs/de.dropkeep.json"


@pytest.fixture
async def session(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "_INSTALLED", None)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'links.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def no_runtime_refresh(monkeypatch):
    async def refresh(_session):
        return None

    monkeypatch.setattr(router, "refresh", refresh)


def store(store_id: str, price: str = ".price") -> dict:
    return {
        "id": store_id,
        "name": store_id.upper(),
        "country": "DE",
        "currency": "EUR",
        "base_url": f"https://{store_id}.example",
        "adapter": {
            "type": "html",
            "search": {"url": f"https://{store_id}.example/search?q={{query}}"},
            "item": "article",
            "fields": {
                "title": {"selector": "h2"},
                "url": {"selector": "a", "attr": "href"},
                "price": {"selector": price},
            },
        },
    }


def pack(version: str, *stores: dict) -> SourcePack:
    return SourcePack.model_validate(
        {
            "schema_version": 1,
            "id": "community.de",
            "name": "German stores",
            "version": version,
            "sources": list(stores),
        }
    )


async def install_from_link(session, offered: SourcePack, chosen: list[str]) -> InstalledPack:
    subset = offered.model_copy(update={"sources": [s for s in offered.sources if s.id in chosen]})
    await service.install(session, subset)
    row = await session.get(InstalledPack, offered.id)
    service.record_origin(row, URL, [s.id for s in offered.sources])
    await session.flush()
    return row


# -- links ---------------------------------------------------------------------


def test_resolves_repositories_files_and_github_blob_links() -> None:
    assert remote.resolve_link("https://github.com/someone/packs") == remote.RepoLink(
        "someone", "packs"
    )
    assert remote.resolve_link("https://github.com/someone/packs.git/") == remote.RepoLink(
        "someone", "packs"
    )
    assert remote.resolve_link("https://github.com/someone/packs/tree/dev/eu") == remote.RepoLink(
        "someone", "packs", "dev", "eu"
    )
    blob = "https://github.com/someone/packs/blob/main/packs/de.dropkeep.json#L3"
    assert remote.resolve_link(blob) == URL
    plain = "https://example.org/de.dropkeep.json"
    assert remote.resolve_link(plain) == plain


@pytest.mark.parametrize(
    "link",
    [
        "http://example.org/de.dropkeep.json",
        "https://user:pw@example.org/pack.json",
        "https://github.com/someone",
        "ftp://example.org/pack.json",
    ],
)
def test_rejects_unusable_links(link) -> None:
    with pytest.raises(ValueError):
        remote.resolve_link(link)


async def test_lists_pack_files_in_a_repository(monkeypatch) -> None:
    seen: list[str] = []
    readme = "https://raw.githubusercontent.com/someone/packs/main/README.md"

    async def download(url):
        seen.append(url)
        return json.dumps(
            [
                {"name": "README.md", "type": "file", "download_url": readme},
                {"name": "de.dropkeep.json", "type": "file", "download_url": URL},
                {"name": "old", "type": "dir", "download_url": None},
            ]
        )

    monkeypatch.setattr(remote, "download", download)
    found = await remote.list_repo_packs(remote.RepoLink("someone", "packs"))
    assert found == [{"name": "de.dropkeep.json", "url": URL}]
    assert seen == ["https://api.github.com/repos/someone/packs/contents/packs"]


async def test_repository_without_packs_folder_falls_back_to_top_level(monkeypatch) -> None:
    async def download(url):
        if url.endswith("/contents/packs?ref=dev"):
            raise ValueError("404")
        return json.dumps([{"name": "a.dropkeep.yaml", "type": "file", "download_url": URL}])

    monkeypatch.setattr(remote, "download", download)
    found = await remote.list_repo_packs(remote.RepoLink("someone", "packs", "dev"))
    assert [entry["name"] for entry in found] == ["a.dropkeep.yaml"]


async def test_repository_with_no_packs_says_so(monkeypatch) -> None:
    async def download(url):
        return "[]"

    monkeypatch.setattr(remote, "download", download)
    with pytest.raises(ValueError, match="No pack files"):
        await remote.list_repo_packs(remote.RepoLink("someone", "empty"))


async def test_link_endpoint_lists_a_repo_or_returns_the_pack(monkeypatch) -> None:
    document = json.dumps(pack("1.0.0", store("alpha")).model_dump(mode="json"))

    async def download(url):
        if "api.github.com" in url:
            return json.dumps([{"name": "de.dropkeep.json", "type": "file", "download_url": URL}])
        return document

    monkeypatch.setattr(remote, "download", download)
    listed = await router.from_link(router.LinkRequest(url="https://github.com/someone/packs"))
    assert listed == {
        "kind": "repo",
        "repo": "someone/packs",
        "packs": [{"name": "de.dropkeep.json", "url": URL}],
    }
    fetched = await router.from_link(router.LinkRequest(url=URL))
    assert fetched == {"kind": "pack", "url": URL, "document": document}


async def test_link_endpoint_explains_a_missing_file(monkeypatch) -> None:
    async def download(url):
        response = httpx.Response(404, request=httpx.Request("GET", url))
        raise httpx.HTTPStatusError("missing", request=response.request, response=response)

    monkeypatch.setattr(remote, "download", download)
    with pytest.raises(HTTPException) as caught:
        await router.from_link(router.LinkRequest(url=URL))
    assert caught.value.status_code == 422
    assert "HTTP 404" in caught.value.detail


async def test_link_endpoint_rejects_a_file_that_is_not_a_pack(monkeypatch) -> None:
    async def download(url):
        return "<html>not a pack</html>"

    monkeypatch.setattr(remote, "download", download)
    with pytest.raises(HTTPException) as caught:
        await router.from_link(router.LinkRequest(url=URL))
    assert caught.value.status_code == 422


# -- refresh -------------------------------------------------------------------


async def test_refresh_updates_installed_stores_and_adds_only_new_ones_switched_off(
    session,
) -> None:
    offered = pack("1.0.0", store("alpha"), store("beta"))
    await install_from_link(session, offered, ["alpha"])  # the user skipped b

    newer = pack("1.1.0", store("alpha", ".sale-price"), store("beta"), store("gamma"))
    plan = await service.plan_refresh(session, "community.de", newer)
    assert (plan["from_version"], plan["to_version"]) == ("1.0.0", "1.1.0")
    assert [s["id"] for s in plan["updated"]] == ["alpha"]
    assert [s["id"] for s in plan["added"]] == ["gamma"]  # b was offered before and skipped
    assert plan["dropped"] == []
    assert plan["changed"]

    await service.apply_refresh(session, "community.de", newer)
    row = await session.get(InstalledPack, "community.de")
    installed = SourcePack.model_validate(row.document)
    assert installed.version == "1.1.0"
    assert sorted(s.id for s in installed.sources) == ["alpha", "gamma"]
    alpha = next(s for s in installed.sources if s.id == "alpha")
    assert alpha.adapter.fields["price"].selector == ".sale-price"
    assert row.previous is not None  # "Restore previous rules" can undo it
    assert row.origin["known"] == ["alpha", "beta", "gamma"]
    added = await session.scalar(sa.select(Source).where(Source.name == "GAMMA"))
    assert added is not None and not added.enabled

    assert not (await service.plan_refresh(session, "community.de", newer))["changed"]


async def test_refresh_keeps_stores_the_pack_dropped_and_marks_them(session) -> None:
    await install_from_link(
        session, pack("1.0.0", store("alpha"), store("beta")), ["alpha", "beta"]
    )

    newer = pack("2.0.0", store("beta"))
    plan = await service.plan_refresh(session, "community.de", newer)
    assert [s["id"] for s in plan["dropped"]] == ["alpha"]

    await service.apply_refresh(session, "community.de", newer)
    row = await session.get(InstalledPack, "community.de")
    assert sorted(s["id"] for s in row.document["sources"]) == ["alpha", "beta"]
    assert row.origin["dropped"] == ["alpha"]
    assert not (await service.plan_refresh(session, "community.de", newer))["changed"]


async def test_refresh_refuses_a_different_pack(session) -> None:
    await install_from_link(session, pack("1.0.0", store("alpha")), ["alpha"])
    other = pack("1.0.0", store("alpha")).model_copy(update={"id": "someone.else"})
    with pytest.raises(ValueError, match=r"someone\.else"):
        await service.plan_refresh(session, "community.de", other)


async def test_refresh_needs_a_pack_added_from_a_link(session) -> None:
    await service.install(session, pack("1.0.0", store("alpha")))
    with pytest.raises(ValueError, match="not added from a link"):
        await service.plan_refresh(session, "community.de", pack("1.1.0", store("alpha")))


async def test_refresh_endpoint_applies_the_reviewed_document(session) -> None:
    await install_from_link(session, pack("1.0.0", store("alpha")), ["alpha"])
    newer = pack("1.1.0", store("alpha"), store("gamma"))
    result = await router.refresh_apply(
        session,
        "community.de",
        router.RefreshRequest(document=json.dumps(newer.model_dump(mode="json"))),
    )
    assert [s["id"] for s in result["added"]] == ["gamma"]
    row = await session.get(InstalledPack, "community.de")
    assert row.document["version"] == "1.1.0"


async def test_import_with_a_link_records_its_origin(session) -> None:
    offered = pack("1.0.0", store("alpha"), store("beta"))
    subset = offered.model_copy(update={"sources": offered.sources[:1]})
    await router.import_pack(
        session,
        router.ImportRequest(
            document=json.dumps(subset.model_dump(mode="json")),
            origin_url="https://github.com/someone/packs/blob/main/packs/de.dropkeep.json",
            origin_known=["alpha", "beta"],
        ),
    )
    row = await session.get(InstalledPack, "community.de")
    assert row.origin == {"url": URL, "known": ["alpha", "beta"], "dropped": [], "update": None}


# -- daily check ---------------------------------------------------------------


async def test_daily_check_flags_updates_without_applying_them(session, monkeypatch) -> None:
    await install_from_link(session, pack("1.0.0", store("alpha")), ["alpha"])
    newer = pack("1.1.0", store("alpha", ".new"), store("gamma"))

    async def fetch_pack(url):
        assert url == URL
        return "{}", newer

    monkeypatch.setattr(remote, "fetch_pack", fetch_pack)
    assert await service.check_for_updates(session) == 1
    row = await session.get(InstalledPack, "community.de")
    assert row.origin["update"] == {"version": "1.1.0", "updated": 1, "added": 1, "dropped": 0}
    assert row.document["version"] == "1.0.0"  # nothing applied


async def test_daily_check_records_a_broken_link(session, monkeypatch) -> None:
    await install_from_link(session, pack("1.0.0", store("alpha")), ["alpha"])

    async def fetch_pack(url):
        raise ValueError("Source requests must resolve to public internet addresses")

    monkeypatch.setattr(remote, "fetch_pack", fetch_pack)
    assert await service.check_for_updates(session) == 0
    row = await session.get(InstalledPack, "community.de")
    assert "public internet" in row.origin["check_error"]
    assert row.origin["update"] is None


async def test_packs_without_a_link_are_not_checked(session, monkeypatch) -> None:
    await service.install(session, pack("1.0.0", store("alpha")))

    async def fetch_pack(url):
        raise AssertionError("must not fetch")

    monkeypatch.setattr(remote, "fetch_pack", fetch_pack)
    assert await service.check_for_updates(session) == 0
    assert (await session.get(InstalledPack, "community.de")).origin is None
