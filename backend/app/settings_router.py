"""Settings API: LLM configuration saved from the UI (overrides the LLM_* environment)."""
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import llmconf
from app.db.pool import get_pool

router = APIRouter(prefix="/api/settings", tags=["settings"])


class LlmIn(BaseModel):
    """Omitted fields stay as they are; an empty string removes the saved value (falls back to env)."""
    format: Literal["anthropic", "openai", ""] | None = None
    base_url: str | None = Field(None, max_length=500)
    model: str | None = Field(None, max_length=200)
    api_key: str | None = Field(None, max_length=1000)


@router.get("/llm")
async def get_llm() -> dict:
    return llmconf.public()


@router.put("/llm")
async def put_llm(body: LlmIn) -> dict:
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items()}
    if changes:
        await llmconf.save(await get_pool(), changes)
    return llmconf.public()


@router.post("/llm/test")
async def test_llm() -> dict:
    """One tiny tool-calling request with the effective config. Errors never echo the key."""
    from app.runner import llm
    if not llmconf.available():
        return {"ok": False, "error": "No API key is configured"}
    tool = {"name": "echo", "description": "Echo text back.",
            "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}
    try:
        r = await llm.call("You are a connectivity test. Call the echo tool with text 'ok'.",
                           [{"role": "user", "content": "go"}], [tool], 200)
    except Exception as e:  # noqa: BLE001 - report any failure to the UI
        msg = str(e)
        key = llmconf.current()["api_key"]
        if len(key) >= 6:
            msg = msg.replace(key, "***")
        return {"ok": False, "error": msg[:500]}
    used_tool = any(b.get("type") == "tool_use" for b in r.get("content", []))
    return {"ok": True, "tool_calling": used_tool, "model": llmconf.current()["model"], "usage": r.get("usage")}
