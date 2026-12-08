"""Source packs fetched from a link: a pack file URL or a GitHub repository.

A link is resolved to one of two things:

* a pack file: any public ``https`` URL, with GitHub ``blob`` links rewritten to
  their raw file on ``raw.githubusercontent.com``;
* a GitHub repository (``github.com/<owner>/<repo>``, optionally ``/tree/<ref>``):
  its ``packs/`` folder (or, failing that, its top level) is listed through the
  public GitHub contents API so the user can pick a pack file.

Downloads go through the same transport as imported store rules: public
addresses only, the resolved IP pinned per hop, at most 3 MB.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from dropkeep.packs.adapter import fetch_public
from dropkeep.packs.schema import SourcePack, public_url, read_pack

PACK_SUFFIXES = (".dropkeep.json", ".dropkeep.yaml", ".dropkeep.yml")
_GITHUB = {"github.com", "www.github.com"}
_REPO = re.compile(r"^/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/tree/([^/]+)(?:/(.*))?)?/?$")
_BLOB = re.compile(r"^/([\w.-]+)/([\w.-]+)/(?:blob|raw)/([^/]+)/(.+)$")
_RPS = 1.0


@dataclass(frozen=True)
class RepoLink:
    owner: str
    repo: str
    ref: str | None = None
    path: str | None = None


def resolve_link(url: str) -> str | RepoLink:
    """A pack file URL to download, or the GitHub repository the link points at."""
    url = public_url(url.strip().split("#", 1)[0])
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ValueError("Use an https link")
    if parts.hostname in _GITHUB:
        if blob := _BLOB.match(parts.path):
            owner, repo, ref, path = blob.groups()
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
        if repo := _REPO.match(parts.path):
            owner, name, ref, path = repo.groups()
            return RepoLink(owner, name, ref, (path or "").strip("/") or None)
        raise ValueError("This GitHub link is not a repository or a file in one")
    return url


async def download(url: str) -> str:
    """Fetch a public text file. Redirects must stay on the link's own host."""
    host = urlsplit(url).hostname or ""
    return await fetch_public(url, [host], _RPS)


async def list_repo_packs(link: RepoLink) -> list[dict[str, str]]:
    """Pack files in a repository's ``packs/`` folder, or its top level."""
    folders = [link.path] if link.path else ["packs", ""]
    for folder in folders:
        api = f"https://api.github.com/repos/{link.owner}/{link.repo}/contents/{folder or ''}"
        if link.ref:
            api += f"?ref={link.ref}"
        try:
            listing = json.loads(await download(api))
        except (ValueError, OSError, httpx.HTTPError):
            continue
        if not isinstance(listing, list):
            continue
        packs = [
            {"name": entry["name"], "url": entry["download_url"]}
            for entry in listing
            if isinstance(entry, dict)
            and entry.get("type") == "file"
            and str(entry.get("name", "")).endswith(PACK_SUFFIXES)
            and str(entry.get("download_url") or "").startswith(
                "https://raw.githubusercontent.com/"
            )
        ]
        if packs:
            return sorted(packs, key=lambda entry: entry["name"])
    raise ValueError(
        f"No pack files (*.dropkeep.json) found in {link.owner}/{link.repo}. "
        "Link to the pack file itself instead."
    )


async def fetch_pack(url: str) -> tuple[str, SourcePack]:
    """Download and validate the pack at a file URL."""
    document = await download(url)
    return document, read_pack(document)
