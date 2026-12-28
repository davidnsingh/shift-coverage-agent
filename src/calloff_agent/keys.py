"""API keys: read from the environment or `.env`, stored with owner-only permissions."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

KEY_FILE = Path(__file__).resolve().parents[2] / ".env"     # git ignores it


def _checked(key: str) -> str:
    key = key.strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("That doesn't look like an API key. Nothing was saved or sent.")
    return key


def _lines() -> list:
    return KEY_FILE.read_text(encoding="utf-8").splitlines() if KEY_FILE.exists() else []


def load_key(name: str) -> Optional[str]:
    """From the environment if set there, otherwise from .env. None if there isn't one."""
    found = os.environ.get(name) or next(
        (line.split("=", 1)[1].strip().strip("'\"") for line in _lines() if line.startswith(f"{name}=")), "")
    return _checked(found) if found else None


def save_key(key: str, name: str) -> None:
    """Write the key to .env, readable only by the current user. Other lines are kept."""
    lines = [f"{name}={_checked(key)}"] + [line for line in _lines() if not line.startswith(f"{name}=")]
    KEY_FILE.touch(mode=0o600)
    KEY_FILE.chmod(0o600)
    KEY_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
