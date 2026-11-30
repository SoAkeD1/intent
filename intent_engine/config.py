"""Loads config.yaml and .env once; every module reads settings from here."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@lru_cache(maxsize=1)
def settings() -> dict:
    path = Path(os.environ.get("INTENT_CONFIG", ROOT / "config.yaml"))
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def section(name: str) -> dict:
    return settings().get(name, {})


def path(rel: str) -> Path:
    """Resolve a config path relative to the project root and make its parent."""
    p = Path(rel)
    if not p.is_absolute():
        p = ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p
