"""Effective LLM configuration: values saved from the Settings page override the LLM_* environment.

Every reader (runner, review chat, side questions, profile tool) calls `current()` instead of reading
os.environ, so a change saved in the UI applies to the next LLM call without a restart. Saved values
live in the `app_settings` table and are cached here; `load()` fills the cache at startup.

The API key never leaves this module through the HTTP API: `public()` reports only whether it is set.
"""
import os
from typing import Any

FORMATS = ("anthropic", "openai")
DEFAULT_MODEL = "claude-sonnet-5-5"
_KEYS = {"format": "llm.format", "base_url": "llm.base_url", "model": "llm.model", "api_key": "llm.api_key"}
_ENV = {"format": "LLM_FORMAT", "base_url": "LLM_BASE_URL", "model": "LLM_MODEL", "api_key": "LLM_API_KEY"}

_saved: dict[str, str] = {}  # field -> value saved in the database (only non-empty values)


def _pick(field: str) -> tuple[str, str]:
    """(value, source) for one field. Saved settings win over the environment; empty means unset."""
    v = _saved.get(field, "")
    if v:
        return v, "settings"
    v = (os.environ.get(_ENV[field]) or "").strip()
    return (v, "env") if v else ("", "default")


def current() -> dict[str, str]:
    """Resolved config used for calls: {format, base_url, model, api_key}, with defaults filled in."""
    fmt = (_pick("format")[0] or "anthropic").lower()
    default_base = "https://api.openai.com/v1" if fmt == "openai" else "https://api.anthropic.com"
    return {
        "format": fmt,
        "base_url": (_pick("base_url")[0] or default_base).rstrip("/"),
        "model": _pick("model")[0] or DEFAULT_MODEL,
        "api_key": _pick("api_key")[0],
    }


def available() -> bool:
    return bool(current()["api_key"])


def public() -> dict[str, Any]:
    """Settings-page DTO. Contains no key material, only whether a key is set and where it comes from."""
    cur = current()
    src = {f: _pick(f)[1] for f in _KEYS}
    return {
        "format": cur["format"], "base_url": cur["base_url"], "model": cur["model"],
        "api_key_set": bool(cur["api_key"]),
        "sources": src,
        "saved": {f: (f in _saved) for f in _KEYS},
    }


async def load(pool: Any) -> None:
    rows = await pool.fetch("SELECT key, value FROM app_settings WHERE key LIKE 'llm.%'")
    by_key = {r["key"]: r["value"] for r in rows}
    _saved.clear()
    for field, key in _KEYS.items():
        if by_key.get(key):
            _saved[field] = by_key[key]


async def save(pool: Any, changes: dict[str, str | None]) -> None:
    """Apply changes: a string stores the value, None or "" removes the override (falls back to env)."""
    async with pool.acquire() as conn, conn.transaction():
        for field, value in changes.items():
            key = _KEYS[field]
            value = (value or "").strip()
            if value:
                await conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES ($1,$2) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()", key, value)
            else:
                await conn.execute("DELETE FROM app_settings WHERE key=$1", key)
    await load(pool)
