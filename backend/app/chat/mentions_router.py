"""GET /api/tasks/{task_id}/chat/mentions: search for the `@` picker (CONTRACT4 "Endpoints").

The route path is absolute: include this router on the app (or on a router WITHOUT a prefix).
"""
from fastapi import APIRouter, HTTPException

from app.chat.mentions import INT64_MAX, KINDS, MentionError, search_mentions
from app.db.pool import get_pool

router = APIRouter(tags=["chat"])
mentions_router = router  # CONTRACT4 calls it `mentions_router`; app.chat.router imports it as `router`


@router.get("/api/tasks/{task_id}/chat/mentions")
async def chat_mentions(task_id: int, kind: str = "", q: str = "", cursor: str = "") -> dict:
    """Records of the task that can be referenced from a chat message, newest first (20 per page)."""
    kind = kind.strip().lower()
    if kind not in KINDS:
        raise HTTPException(400, f"{'Unknown kind' if kind else 'kind is required'}; use one of: {', '.join(KINDS)}")
    pool = await get_pool()
    alive = 0 < task_id <= INT64_MAX and await pool.fetchval(
        "SELECT 1 FROM tasks WHERE id = $1 AND deleted_at IS NULL", task_id)
    if not alive:
        raise HTTPException(404, "task not found")
    try:
        return await search_mentions(pool, task_id, kind, q, cursor or None)
    except MentionError as e:
        raise HTTPException(400, e.message) from e
