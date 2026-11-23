"""HTTP API of side questions (CONTRACT5), all under /api/tasks/{task_id}/chat/sessions/{sid}/side-questions.

Thin layer over `app.chat.side`; every error is a `{detail}` response (ChatError). Included from app/main.py.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from app.chat import side
from app.db.pool import get_pool

BASE = "/api/tasks/{task_id}/chat/sessions/{sid}/side-questions"
router = APIRouter(tags=["chat-side"])


class AskIn(BaseModel):
    """Loosely typed on purpose: a wrong type is a 400 from the engine, like an empty question."""

    question: Any = ""
    client_request_id: Any = ""


def _opt_int(value: str | None, name: str) -> int | None:
    """Optional integer query value; an empty one (`before_id=`) counts as absent, garbage is a 422."""
    if value is None or not value.strip():
        return None
    try:
        return int(value)
    except ValueError:
        raise HTTPException(422, f"{name} must be an integer") from None


@router.get(BASE)
async def list_side_questions(task_id: int, sid: int, before_id: str | None = None, limit: str | None = None) -> dict:
    return await side.list_items(await get_pool(), task_id, sid, _opt_int(before_id, "before_id"),
                                 _opt_int(limit, "limit"))


@router.post(BASE, status_code=202)
async def ask_side_question(task_id: int, sid: int, response: Response, body: AskIn | None = None) -> dict:
    row, created = await side.ask(await get_pool(), task_id, sid, body.question if body else "",
                                  body.client_request_id if body else "")
    if not created:  # idempotent replay of an earlier request
        response.status_code = 200
    return row


@router.delete(BASE)
async def clear_side_questions(task_id: int, sid: int) -> dict:
    return {"ok": True, "deleted": await side.clear(await get_pool(), task_id, sid)}


@router.post(BASE + "/{qid}/cancel")
async def cancel_side_question(task_id: int, sid: int, qid: int) -> dict:
    return {"cancelled": await side.cancel(await get_pool(), task_id, sid, qid)}
