# ruff: noqa: F401, F811  (pytest fixtures are imported by name and used as arguments)
import uuid

import pytest
from support.chat_fixtures import client, pool

from app import llmconf
from app.runner import llm

FIELDS = {"format": "", "base_url": "", "model": "", "api_key": ""}


@pytest.fixture
async def clean_llm(pool, monkeypatch):
    """Isolate LLM settings: no env values, and saved rows removed after the test."""
    for k in ("LLM_FORMAT", "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    await llmconf.save(pool, dict(FIELDS))
    yield
    await llmconf.save(pool, dict(FIELDS))


async def test_llm_settings_override_env_and_hide_key(client, clean_llm, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "env-model")
    r = (await client.get("/api/settings/llm")).json()
    assert r["model"] == "env-model" and r["sources"]["model"] == "env" and r["api_key_set"] is False

    secret = "sk-test-" + uuid.uuid4().hex
    r = await client.put("/api/settings/llm", json={"model": "ui-model", "api_key": secret, "format": "openai"})
    body = r.json()
    assert r.status_code == 200 and secret not in r.text
    assert body["model"] == "ui-model" and body["sources"]["model"] == "settings" and body["api_key_set"] is True
    assert body["base_url"] == "https://api.openai.com/v1"
    assert llm._cfg() == ("openai", "https://api.openai.com/v1", secret, "ui-model")

    # omitted fields are kept; an empty string removes the override and falls back to env
    body = (await client.put("/api/settings/llm", json={"model": ""})).json()
    assert body["model"] == "env-model" and body["api_key_set"] is True


async def test_llm_test_endpoint_reports_without_key(client, clean_llm):
    r = (await client.post("/api/settings/llm/test")).json()
    assert r == {"ok": False, "error": "No API key is configured"}


async def test_llm_test_endpoint_masks_key_in_errors(client, clean_llm, monkeypatch):
    secret = "sk-test-" + uuid.uuid4().hex
    await client.put("/api/settings/llm", json={"api_key": secret})

    async def boom(*a, **kw):
        raise llm.LLMError(f"HTTP 401 bad key {secret}")
    monkeypatch.setattr(llm, "call", boom)
    r = await client.post("/api/settings/llm/test")
    assert r.json()["ok"] is False and secret not in r.text and "***" in r.text


async def test_template_crud(client):
    name = f"tpl-{uuid.uuid4().hex[:8]}"
    r = await client.post("/api/templates", json={"name": name, "description": "d", "goal": "g",
                                                   "goals": ["a", "  ", "b"], "timeout_seconds": 60})
    assert r.status_code == 201
    t = r.json()
    try:
        assert t["goals"] == ["a", "b"] and t["timeout_seconds"] == 60
        assert (await client.post("/api/templates", json={"name": name, "goal": "x"})).status_code == 409
        listed = (await client.get("/api/templates")).json()["templates"]
        assert any(x["id"] == t["id"] for x in listed)
        p = (await client.patch(f"/api/templates/{t['id']}", json={"goal": "g2", "goals": ["c"]})).json()
        assert p["goal"] == "g2" and p["goals"] == ["c"] and p["description"] == "d"
    finally:
        assert (await client.delete(f"/api/templates/{t['id']}")).status_code == 200
    assert (await client.delete(f"/api/templates/{t['id']}")).status_code == 404
