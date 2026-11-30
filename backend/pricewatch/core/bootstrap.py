"""Persist local credentials without requiring an .env file on first startup."""

import json
import os
import secrets
import time
from pathlib import Path

from pricewatch.config import settings


def write_private(path: Path, text: str) -> None:
    with open(path, "w", opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
        handle.write(text)
    path.chmod(0o600)
    if os.getuid() == 0:
        owner = path.parent.stat()
        os.chown(path, owner.st_uid, owner.st_gid)


def create_pairing_code() -> str:
    code = secrets.token_urlsafe(24)
    write_private(
        settings.data_dir / "pairing.json", json.dumps({"code": code, "expires": time.time() + 600})
    )
    return code


def ensure_credentials() -> str | None:
    """Return a first-run pairing code, or None for an existing installation."""
    if settings.api_token and settings.api_token != "change-me":  # noqa: S105 - placeholder default
        return None
    path = settings.data_dir / "api-token"
    if path.exists():
        settings.api_token = path.read_text().strip()
        if not settings.api_token:
            raise RuntimeError(f"Empty credential file: {path}")
        return None
    settings.api_token = secrets.token_urlsafe(32)
    write_private(path, settings.api_token + "\n")
    return create_pairing_code()


def consume_pairing_code(code: str) -> str:
    path = settings.data_dir / "pairing.json"
    try:
        pairing = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        raise ValueError("No pairing code. Generate one with `pricewatch pair`.") from None
    if time.time() > pairing["expires"] or not secrets.compare_digest(code, pairing["code"]):
        raise ValueError("Invalid or expired pairing code")
    path.unlink()  # no await between verification and consumption
    return settings.api_token
