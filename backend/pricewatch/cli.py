"""`pricewatch` command line: run the app, exercise adapters, inspect state."""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from pricewatch.config import REPO_ROOT, settings

app = typer.Typer(help="PriceWatch: product & real-estate price tracking", no_args_is_help=True)
adapter_app = typer.Typer(help="Develop and test source adapters", no_args_is_help=True)
llm_app = typer.Typer(help="Local LLM setup", no_args_is_help=True)
db_app = typer.Typer(help="Database maintenance", no_args_is_help=True)
app.add_typer(adapter_app, name="adapter")
app.add_typer(llm_app, name="llm")
app.add_typer(db_app, name="db")

console = Console()


def _run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------
# Setup & services
# --------------------------------------------------------------------------
@app.command()
def init(force: bool = typer.Option(False, help="Overwrite an existing .env")) -> None:
    """Create the database and write a .env with a fresh API token. No stores are installed."""

    async def work():
        from pricewatch.adapters.base import load_adapters
        from pricewatch.core.db import init_db, session_scope
        from pricewatch.tasks.runner import sync_sources

        await init_db()
        load_adapters()
        async with session_scope() as session:
            return await sync_sources(session)

    env_path = REPO_ROOT / ".env"
    if not env_path.exists() or force:
        token = secrets.token_urlsafe(32)
        env_path.write_text(
            "# PriceWatch configuration. Everything here is optional except the\n"
            "# API token, which is generated for you.\n"
            f"PW_API_TOKEN={token}\n"
            "\n# Telegram (create a bot with @BotFather, then pair from Settings)\n"
            "PW_TELEGRAM_BOT_TOKEN=\n"
            "\n# Local LLM (optional - everything degrades gracefully without it)\n"
            "PW_OLLAMA_URL=http://127.0.0.1:11434\n"
            "PW_LLM_MODEL=qwen3:8b\n"
            "PW_EMBED_MODEL=bge-m3\n"
            "\n# Notifications\n"
            "PW_DIGEST_HOUR=8\n"
            "PW_DIGEST_MINUTE=30\n"
            "PW_QUIET_HOURS_START=22\n"
            "PW_QUIET_HOURS_END=8\n"
        )
        env_path.chmod(0o600)
        console.print(f"[green]Wrote {env_path}[/green]")
        console.print(f"API token: [bold]{token}[/bold]")
    else:
        console.print(
            f"[yellow]{env_path} exists; leaving it alone (use --force to replace)[/yellow]"
        )

    created = _run(work())
    from pricewatch.core.db import secure_storage_permissions

    secure_storage_permissions()
    console.print(f"[green]Database ready. Registered {created} new sources.[/green]")


@app.command()
def serve(
    host: str = typer.Option(None), port: int = typer.Option(None), reload: bool = False
) -> None:
    """Run the API, the scheduler and the web UI in one process."""
    import uvicorn

    uvicorn.run(
        "pricewatch.api.app:app",
        host=host or settings.api_host,
        port=port or settings.api_port,
        reload=reload,
    )


@app.command()
def worker() -> None:
    """Run only the scheduler (when the API runs with PW_RUN_SCHEDULER=0)."""
    from pricewatch.tasks.scheduler import run_forever

    _run(run_forever())


@app.command()
def bot() -> None:
    """Run the Telegram bot."""
    from pricewatch.bot.main import run_bot

    _run(run_bot())


# --------------------------------------------------------------------------
# Adapters
# --------------------------------------------------------------------------
@adapter_app.command("list")
def adapter_list() -> None:
    """Show every registered adapter."""
    from pricewatch.adapters.base import all_adapters

    table = Table("slug", "name", "kind", "produces", "tier", "rps", "every")
    for slug, adapter in sorted(all_adapters().items()):
        spec = adapter.spec
        table.add_row(
            slug,
            spec.name,
            spec.kind.value,
            adapter.listing_kind.value if adapter.listing_kind else "offers",
            spec.default_tier.value,
            f"{spec.rate_limit_rps:g}",
            f"{spec.schedule_minutes}m",
        )
    console.print(table)


@adapter_app.command("test")
def adapter_test(
    slug: str,
    query: str = typer.Option(None, "--query", "-q"),
    url: str = typer.Option(None, "--url", help="Test fetch_item on one URL instead"),
    limit: int = 5,
    crawl: bool = typer.Option(False, help="Use crawl() instead of search()"),
) -> None:
    """Run an adapter against the live site and print what it parsed."""

    async def work() -> list[Any]:
        from pricewatch.adapters.base import get_adapter
        from pricewatch.core.schemas import Filters

        adapter = get_adapter(slug)
        if adapter is None:
            console.print(f"[red]No adapter '{slug}'[/red]")
            raise typer.Exit(2)

        if url:
            item = await adapter.fetch_item(url)
            return [item] if item else []

        filters = Filters(limit=limit, max_pages=1)
        items = []
        generator = adapter.crawl(query, filters) if crawl else adapter.search(query or "", filters)
        async for item in generator:
            items.append(item)
            if len(items) >= limit:
                break
        return items

    items = _run(work())
    if not items:
        console.print(
            "[red]No items parsed.[/red] The selectors may be stale or the site blocked us."
        )
        raise typer.Exit(1)

    table = Table("id", "title", "price", "extra", show_lines=False)
    for item in items:
        extra = []
        if item.location:
            extra.append(item.location)
        if item.area_m2:
            extra.append(f"{item.area_m2:g} m²")
        if item.rooms:
            extra.append(f"{item.rooms} rooms")
        table.add_row(
            item.external_id[:18],
            item.title[:58],
            f"{item.price} {item.currency}" if item.price is not None else "-",
            " · ".join(extra)[:30],
        )
    console.print(table)
    console.print(f"[green]{len(items)} items parsed.[/green]")


@adapter_app.command("validate")
def adapter_validate() -> None:
    """Lint every declarative YAML adapter."""
    import yaml

    from pricewatch.adapters.declarative_engine import DECLARATIVE_DIR, validate_declarative

    problems = 0
    for path in sorted(DECLARATIVE_DIR.glob("*.y*ml")):
        config = yaml.safe_load(path.read_text()) or {}
        issues = validate_declarative(config)
        if issues:
            problems += 1
            console.print(f"[red]{path.name}[/red]")
            for issue in issues:
                console.print(f"  • {issue}")
        else:
            console.print(f"[green]{path.name}[/green] ok")
    raise typer.Exit(1 if problems else 0)


@adapter_app.command("snapshot")
def adapter_snapshot(slug: str, query: str = "test", name: str | None = None) -> None:
    """Save a live page as a test fixture."""
    fixtures = Path(__file__).parents[1] / "tests" / "fixtures"
    if not fixtures.is_dir():
        console.print("Run this command from a development checkout with test fixtures.")
        raise typer.Exit(2)

    async def work() -> str | None:
        from pricewatch.adapters.base import get_adapter

        adapter = get_adapter(slug)
        if adapter is None:
            console.print(f"[red]No adapter '{slug}'[/red]")
            raise typer.Exit(2)
        urls = []
        if hasattr(adapter, "search_urls"):
            from pricewatch.core.schemas import Filters

            urls = adapter.search_urls(query, Filters(max_pages=1))
        if not urls:
            urls = [adapter.spec.base_url]
        result = await adapter.fetch(urls[0], use_cache=False)
        if not result.ok:
            console.print(
                f"[red]Fetch failed: status={result.status} blocked={result.blocked}[/red]"
            )
            raise typer.Exit(1)
        target = fixtures / (name or f"{slug}_search.html")
        target.write_text(result.text)
        return str(target)

    console.print(f"[green]Wrote {_run(work())}[/green]")


@adapter_app.command("run")
def adapter_run(slug: str, query: str = typer.Option(None, "-q")) -> None:
    """Do a full run: fetch, store, match, evaluate watches."""
    from pricewatch.tasks.runner import run_source

    result = _run(run_source(slug, query=query, trigger="manual"))
    console.print(result)


@adapter_app.command("extract-brochures")
def adapter_extract_brochures(
    brochure_id: int = typer.Option(None, "--id", help="One brochure row id (re-reads it)"),
    limit: int = typer.Option(2, "--limit", help="Unread brochures to process"),
) -> None:
    """Read products out of brochure PDFs with the vision model (Burlex)."""
    from pricewatch.promos.brochure_extract import extract_brochure, extract_pending

    result = _run(extract_brochure(brochure_id) if brochure_id else extract_pending(limit))
    console.print(result)


# --------------------------------------------------------------------------
# LLM
# --------------------------------------------------------------------------
@llm_app.command("status")
def llm_status() -> None:
    """Report whether Ollama is reachable and which models are installed."""

    async def work():
        from pricewatch.llm.embeddings import describe_backend

        return await describe_backend()

    info = _run(work())
    from pricewatch.llm.client import llm

    label = "LM Studio" if llm.provider == "lm_studio" else "Ollama"
    if info["ollama_available"]:
        console.print(f"[green]{label} reachable at {llm.url}[/green]")
        console.print(f"Models: {', '.join(info['installed_models']) or '(none pulled)'}")
        console.print(
            f"Chat: {settings.llm_model} · Vision: {settings.llm_vision_model or settings.llm_model}"
        )
    else:
        console.print(f"[yellow]{label} not reachable at {llm.url}[/yellow]")
    if info["using_fallback"]:
        console.print(
            "[yellow]Using local hashed embeddings.[/yellow] Matching still works, but is "
            "lexical rather than semantic. Run `pricewatch llm setup` for the full quality."
        )
    else:
        console.print(f"[green]Embeddings: {info['embed_model']}[/green]")


@llm_app.command("setup")
def llm_setup() -> None:
    """Pull the chat and embedding models."""

    async def work():
        from pricewatch.llm.client import llm

        if not await llm.available(force=True):
            console.print(
                f"[red]Ollama is not running at {settings.ollama_url}.[/red]\n"
                "Install it from https://ollama.com, then re-run this command."
            )
            raise typer.Exit(1)
        for model in (settings.llm_model, settings.embed_model):
            if await llm.has_model(model):
                console.print(f"[green]{model} already installed[/green]")
                continue
            console.print(f"Pulling {model}…")
            if not await llm.pull(model):
                console.print(f"[red]Failed to pull {model}[/red]")

    _run(work())


@llm_app.command("reindex")
def llm_reindex(limit: int | None = None) -> None:
    """Recompute embeddings (run this after installing Ollama)."""

    async def work():
        from pricewatch.api.routers.system import reindex_embeddings
        from pricewatch.core.db import session_scope

        async with session_scope() as session:
            return await reindex_embeddings(session, limit)

    console.print(_run(work()))


# --------------------------------------------------------------------------
# Database & ops
# --------------------------------------------------------------------------
@db_app.command("sync-sources")
def db_sync_sources() -> None:
    """Create source rows for any newly added adapters."""

    async def work():
        from pricewatch.adapters.base import load_adapters
        from pricewatch.core.db import session_scope
        from pricewatch.tasks.runner import sync_sources

        load_adapters(force=True)
        async with session_scope() as session:
            return await sync_sources(session)

    console.print(f"[green]Created {_run(work())} sources[/green]")


@db_app.command("backup")
def db_backup() -> None:
    from pricewatch.tasks.runner import backup_database

    path = _run(backup_database())
    console.print(f"[green]{path}[/green]" if path else "[yellow]Nothing to back up[/yellow]")


@db_app.command("restore")
def db_restore(
    backup: Path = typer.Argument(..., exists=True, dir_okay=False, help="Backup .db to restore"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
) -> None:
    """Replace the live SQLite database with a backup. Stop `pricewatch serve` first."""
    import shutil
    import sqlite3
    from datetime import datetime

    from sqlalchemy.engine import make_url

    if not settings.is_sqlite:
        raise typer.BadParameter("restore only supports the SQLite backend")

    def counts(path: Path) -> dict[str, int]:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            return {
                t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608 - table names are a fixed tuple
                for t in ("products", "offers", "listings", "price_points", "watches")
            }

    with sqlite3.connect(f"file:{backup}?mode=ro", uri=True) as conn:
        verdict = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if verdict != "ok":
        console.print(f"[red]Backup failed integrity check: {verdict}[/red]")
        raise typer.Exit(1)

    db_path = Path(make_url(settings.database_url).database)
    wal = Path(f"{db_path}-wal")
    if wal.exists() and wal.stat().st_size > 0:
        console.print(
            "[yellow]A non-empty WAL exists - the server is probably still running.[/yellow]"
        )
    if not yes and not typer.confirm(f"Replace {db_path} with {backup}?"):
        raise typer.Abort()

    if db_path.exists():
        backups = settings.data_dir / "backups"
        backups.mkdir(exist_ok=True, mode=0o700)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        safety = backups / f"pricewatch-pre-restore-{stamp}.db"
        # The backup API folds any pending WAL into the copy, unlike a plain file copy.
        with sqlite3.connect(db_path) as src, sqlite3.connect(safety) as dst:
            src.backup(dst)
        safety.chmod(0o600)
        console.print(f"Saved current database to {safety}")
    for side in (wal, Path(f"{db_path}-shm")):
        side.unlink(missing_ok=True)
    shutil.copy2(backup, db_path)
    db_path.chmod(0o600)

    table = Table("table", "rows")
    for name, value in counts(db_path).items():
        table.add_row(name, str(value))
    console.print(f"[green]Restored {backup} -> {db_path}[/green]")
    console.print(table)
    console.print("Run `uv run alembic upgrade head` if the backup predates the current schema.")


@db_app.command("housekeeping")
def db_housekeeping() -> None:
    from pricewatch.tasks.runner import housekeeping

    console.print(_run(housekeeping()))


@app.command()
def status() -> None:
    """Summarise what is being tracked."""

    async def work():
        from pricewatch.analytics.queries import overview
        from pricewatch.core.db import session_scope

        async with session_scope() as session:
            return await overview(session)

    stats = _run(work())
    table = Table("metric", "value")
    for key, value in stats.items():
        table.add_row(key.replace("_", " "), str(value))
    console.print(table)


@app.command()
def digest(force: bool = True) -> None:
    """Build and send the digest now."""

    async def work():
        from pricewatch.core.db import session_scope
        from pricewatch.notify.digest import build_digest, send_digest

        async with session_scope() as session:
            text, has_content = await build_digest(session)
            console.print(text)
            if force:
                return await send_digest(session, force=True)
            return has_content

    console.print(f"sent={_run(work())}")


@app.command()
def pair() -> None:
    """Generate a one-time browser pairing code (valid for ten minutes)."""
    from pricewatch.core.bootstrap import create_pairing_code, ensure_credentials

    ensure_credentials()
    console.print(create_pairing_code())


pack_app = typer.Typer(
    help="Validate, import, and export portable source packs", no_args_is_help=True
)
app.add_typer(pack_app, name="pack")


@pack_app.command("validate")
def pack_validate(path: Path) -> None:
    import yaml

    from pricewatch.packs.schema import describe_pack_error, read_pack
    from pricewatch.packs.service import check_capabilities

    document = path.read_text()
    try:
        pack = read_pack(document)
    except (ValueError, yaml.YAMLError) as exc:
        console.print("[red]This file could not be imported:[/red]")
        for problem in describe_pack_error(exc, document):
            console.print(f"  - {problem}")
        raise typer.Exit(1) from exc
    check_capabilities(pack)
    console.print(f"Valid: {pack.name}, {len(pack.sources)} sources")


@pack_app.command("import")
def pack_import(path: Path, replace: bool = False, activate: bool = False) -> None:
    from pricewatch.core.db import init_db, session_scope
    from pricewatch.packs.schema import read_pack
    from pricewatch.packs.service import install

    pack = read_pack(path.read_text())

    async def work():
        await init_db()
        async with session_scope() as session:
            return await install(session, pack, replace=replace, activate=activate)

    console.print(_run(work()))


@pack_app.command("export")
def pack_export(
    pack_id: str,
    path: Path,
    source: Annotated[
        list[str] | None, typer.Option(help="Export only this store ID; repeat for more")
    ] = None,
) -> None:
    from pricewatch.core.db import session_scope
    from pricewatch.core.models import InstalledPack
    from pricewatch.packs.schema import SourcePack

    async def work():
        async with session_scope() as session:
            row = await session.get(InstalledPack, pack_id)
            if row is None:
                raise typer.BadParameter("Pack not installed")
            pack = SourcePack.model_validate(row.document)
            if source:
                try:
                    pack = pack.only_sources(source)
                except LookupError as exc:
                    raise typer.BadParameter(str(exc)) from exc
            return pack.model_dump_json(indent=2)

    path.write_text(_run(work()) + "\n")
    console.print(f"Exported {pack_id} to {path}")


@app.command()
def doctor() -> None:
    """Check local storage, migrations, and installed source definitions."""
    import sqlalchemy as sa

    from pricewatch.core.db import init_db, session_scope
    from pricewatch.core.models import InstalledPack, Source
    from pricewatch.packs.schema import SourcePack

    async def work():
        await init_db()
        async with session_scope() as session:
            for row in (await session.scalars(sa.select(InstalledPack))).all():
                SourcePack.model_validate(row.document)
            return await session.scalar(sa.select(sa.func.count()).select_from(Source))

    console.print(f"Storage: {settings.data_dir}")
    console.print(
        f"Database ready; {_run(work())} sources installed. Optional LLM: {settings.llm_enabled}"
    )


if __name__ == "__main__":
    app()
