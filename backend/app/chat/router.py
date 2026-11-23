"""HTTP API of the review chat (CONTRACT4), all under /api/tasks/{task_id}/chat. Included from app/main.py."""
from __future__ import annotations

import importlib

import asyncpg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.chat import manager, service, side
from app.db.pool import get_pool

try:  # Backend-B owns GET /chat/mentions; tolerate only that exact module being absent
    from app.chat.mentions_router import router as mentions_router
except ModuleNotFoundError as _e:
    if _e.name != "app.chat.mentions_router":
        raise
    mentions_router = None

BASE = "/api/tasks/{task_id}/chat"
router = APIRouter(tags=["chat"])


class SessionIn(BaseModel):
    title: str | None = None


class TitleIn(BaseModel):
    title: str = ""


class SendIn(BaseModel):
    message: str = ""
    session_id: str | int | None = None


def _session_id(v: str | int | None) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except ValueError:
        raise HTTPException(400, "Invalid session_id") from None


async def _expand(pool: object, task_id: int, text: str) -> tuple[str, list[dict]]:
    """Expand `@[kind#id label]` mentions with Backend-B's `expand_message`. -> (text for the LLM, mentions)."""
    if "@[" not in text:
        return text, []
    try:
        mod = importlib.import_module("app.chat.mentions")
    except ModuleNotFoundError as e:
        if e.name != "app.chat.mentions":
            raise
        return text, []  # not available yet: treat the message as plain text
    try:
        expanded = await mod.expand_message(pool, task_id, text)
    except Exception as e:
        error_cls = getattr(mod, "MentionError", None)
        if error_cls is not None and isinstance(e, error_cls):
            raise HTTPException(400, getattr(e, "message", None) or str(e)) from None
        raise
    refs = [{"kind": str(r.get("kind", "")), "id": str(r.get("id", "")), "label": str(r.get("label", ""))[:200]}
            for r in expanded.refs]
    return (expanded.text, refs) if refs else (text, [])


@router.get(BASE + "/sessions")
async def list_sessions(task_id: int) -> dict:
    pool = await get_pool()
    await service.ensure_task(pool, task_id)
    return await service.list_sessions(pool, task_id, manager.running_session(task_id))


@router.post(BASE + "/sessions", status_code=201)
async def create_session(task_id: int, body: SessionIn | None = None) -> dict:
    pool = await get_pool()
    await service.ensure_task(pool, task_id)
    return await service.create_session(pool, task_id, (body.title if body else None) or "",
                                        manager.running_session(task_id))


@router.patch(BASE + "/sessions/{sid}")
async def rename_session(task_id: int, sid: int, body: TitleIn) -> dict:
    return await service.rename_session(await get_pool(), task_id, sid, body.title, manager.running_session(task_id))


@router.delete(BASE + "/sessions/{sid}")
async def delete_session(task_id: int, sid: int) -> dict:
    pool = await get_pool()
    running = manager.running_session(task_id)
    await service.require_session(pool, task_id, sid)  # 404 first: a wrong task id must not cancel anything
    if running != sid:  # a session whose turn is running is refused below and stays as it is
        await side.cancel_session(sid)  # its running side question would die with the cascade anyway
    await service.delete_session(pool, task_id, sid, running)
    return {"ok": True}


@router.get(BASE + "/sessions/{sid}/messages")
async def list_messages(task_id: int, sid: int, after_id: int | None = None, before_id: int | None = None,
                        limit: int | None = None) -> dict:
    return await service.list_messages(await get_pool(), task_id, sid, after_id, before_id, limit)


@router.get(BASE + "/sessions/{sid}/messages/{mid}")
async def get_message(task_id: int, sid: int, mid: int) -> dict:
    return await service.get_message(await get_pool(), task_id, sid, mid)


@router.post(BASE, status_code=202)
async def send(task_id: int, body: SendIn) -> dict:
    pool = await get_pool()
    await service.ensure_task(pool, task_id)
    text = body.message
    if not text.strip():
        raise HTTPException(400, "Message is empty")
    if len(text) > service.MAX_MESSAGE:
        raise HTTPException(400, f"Message is too long (max {service.MAX_MESSAGE} characters)")
    sid = _session_id(body.session_id)
    if sid is not None:
        await service.require_session(pool, task_id, sid)
    if not manager.llm_available():
        raise HTTPException(503, manager.NO_LLM_MESSAGE)
    if manager.is_busy(task_id):  # cheap early answer; start_turn below is the authority
        raise HTTPException(409, manager.BUSY_MESSAGE)
    llm_text, mentions = await _expand(pool, task_id, text)
    async with manager.start_lock(task_id):  # one winner picks/creates the session, so no stray empty session
        if sid is None:
            sid = await service.current_session_id(pool, task_id)
            if sid is None:
                sid = int((await service.create_session(pool, task_id))["id"])
        try:
            mid = await manager.start_turn(pool, task_id, sid, text, llm_text, mentions)
        except manager.Busy:
            raise HTTPException(409, manager.BUSY_MESSAGE) from None
        except asyncpg.ForeignKeyViolationError:  # the session was deleted a moment ago
            raise HTTPException(404, "chat session not found") from None
    return {"status": "accepted", "session_id": str(sid), "message_id": str(mid)}


@router.get(BASE + "/status")
async def chat_status(task_id: int) -> dict:
    await service.ensure_task(await get_pool(), task_id)
    return manager.status(task_id)


@router.post(BASE + "/stop")
async def chat_stop(task_id: int) -> dict:
    await service.ensure_task(await get_pool(), task_id)
    return {"status": manager.stop(task_id)}


if mentions_router is not None:
    router.include_router(mentions_router)
