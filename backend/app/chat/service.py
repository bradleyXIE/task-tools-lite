"""Chat persistence on raw asyncpg: sessions, messages, DTOs and the LLM history rebuild (CONTRACT4).

The `chat_messages` table is both the UI log and the source of the LLM history; `build_history` turns rows back into
Anthropic-style messages every turn. Functions take the asyncpg pool (or a connection) first.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
from collections.abc import Mapping, Sequence
from typing import Any

import asyncpg
from fastapi import HTTPException

DETAIL_CAP = 8000            # list responses cut tool_use / tool_result / thinking details to this many chars
MAX_TITLE = 120
MAX_MESSAGE = 20000
INT64_MAX = 2**63 - 1
OLD_RESULT_CAP = 1500        # tool_result content older than the last 2 turns is cut to this many chars
TRUNC_MARK = "[truncated; call the tool again for details]"
OMITTED_MARK = "[Earlier conversation omitted to fit the context window]"
CLOSING_TEXT = "(Run interrupted before a final answer)"
INTERRUPTED_TEXT = "Interrupted"
KINDS = ("user", "text", "thinking", "tool_use", "tool_result", "result", "error")


class ChatError(HTTPException):
    """A chat failure that FastAPI renders as `{"detail": message}` with the given status."""

    def __init__(self, status_code: int, message: str):
        super().__init__(status_code=status_code, detail=message)
        self.message = message


# ------------------------------------------------------------------ small helpers
def env_int(name: str, default: int) -> int:
    """Positive integer from the environment, read at call time; falls back to `default`."""
    try:
        v = int(os.environ.get(name, default))
    except ValueError:
        return default
    return v if v > 0 else default


def iso(v: Any) -> str | None:
    return v.isoformat() if v else None


def clean(s: Any) -> str:
    """Make text storable: PostgreSQL TEXT rejects NUL and UTF-8 cannot encode lone surrogates."""
    if not isinstance(s, str):
        s = "" if s is None else str(s)
    return s.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _scrub(v: Any) -> Any:
    if isinstance(v, str):
        return clean(v)
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    if isinstance(v, dict):
        return {clean(k): _scrub(x) for k, x in v.items()}
    return v


def _dump(v: Any) -> str | None:
    return None if v is None else json.dumps(_scrub(v), ensure_ascii=False, default=str)


def _j(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def first_line(text: str, limit: int = 200) -> str:
    """First non-empty line of `text`, stripped and cut to `limit` characters."""
    for ln in (text or "").splitlines():
        if ln.strip():
            return ln.strip()[:limit]
    return ""


_MENTION = re.compile(r"@\[(goal|finding|fact|asset|event)#([0-9]+)(?: ([^\]\r\n]*))?\]")


def title_from(text: str, limit: int = 40) -> str:
    """Session title from the first line of the first message: at most `limit` chars, '...' when cut.

    Mention tokens `@[kind#id label]` are shown as `@label` so a title never contains a raw token.
    """
    plain = _MENTION.sub(lambda m: "@" + ((m.group(3) or "").strip() or f"{m.group(1)}#{m.group(2)}"), text or "")
    line = first_line(plain, 10_000)
    return line if len(line) <= limit else line[: limit - 3].rstrip() + "..."


def _i64(n: int, what: str) -> int:
    """`n` when it can be a bigint id, else a 404 (an id outside the range cannot exist; asyncpg would raise)."""
    if not 0 < n <= INT64_MAX:
        raise ChatError(404, f"{what} not found")
    return n


# ------------------------------------------------------------------ DTOs
_SESSION_SQL = """
SELECT s.id, s.task_id, s.seq, s.title, s.created_at, s.updated_at,
       COALESCE(m.messages, 0) AS messages, COALESCE(m.turns, 0) AS turns,
       COALESCE(m.input_tokens, 0) AS input_tokens, COALESCE(m.output_tokens, 0) AS output_tokens
FROM chat_sessions s
LEFT JOIN LATERAL (
  SELECT count(*) AS messages,
         count(*) FILTER (WHERE kind = 'user') AS turns,
         COALESCE(sum(input_tokens) FILTER (WHERE kind = 'result'), 0) AS input_tokens,
         COALESCE(sum(output_tokens) FILTER (WHERE kind = 'result'), 0) AS output_tokens
  FROM chat_messages WHERE session_id = s.id
) m ON true
"""

_CUT = "kind IN ('tool_use', 'tool_result', 'thinking')"
_MSG_COLS = f"""id, session_id, turn, step, kind, tool_name, tool_use_id, is_error, summary,
  CASE WHEN {_CUT} THEN left(detail, {DETAIL_CAP}) ELSE detail END AS detail,
  ({_CUT} AND length(detail) > {DETAIL_CAP}) AS detail_truncated,
  metadata, input_tokens, output_tokens, created_at"""


def session_dto(r: Mapping, running_id: int | None = None) -> dict:
    return {"id": str(r["id"]), "task_id": str(r["task_id"]), "seq": r["seq"], "title": r["title"],
            "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]),
            "messages": int(r["messages"]), "turns": int(r["turns"]),
            "input_tokens": int(r["input_tokens"]), "output_tokens": int(r["output_tokens"]),
            "running": running_id is not None and int(r["id"]) == running_id}


def message_dto(r: Mapping) -> dict:
    return {"id": str(r["id"]), "session_id": str(r["session_id"]), "turn": r["turn"], "step": r["step"],
            "kind": r["kind"], "tool_name": r["tool_name"], "tool_use_id": r["tool_use_id"],
            "is_error": r["is_error"], "summary": r["summary"], "detail": r["detail"],
            "detail_truncated": bool(r["detail_truncated"]), "metadata": _j(r["metadata"]),
            "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"],
            "created_at": iso(r["created_at"])}


# ------------------------------------------------------------------ tasks and sessions
async def ensure_task(pool: Any, task_id: int) -> None:
    """404 for an unknown or soft-deleted task."""
    ok = await pool.fetchval("SELECT 1 FROM tasks WHERE id = $1 AND deleted_at IS NULL", _i64(int(task_id), "task"))
    if ok is None:
        raise ChatError(404, "task not found")


async def require_session(pool: Any, task_id: int, sid: int) -> asyncpg.Record:
    """The session row, 404 when the task is gone or the session belongs to another task."""
    row = await pool.fetchrow(
        "SELECT s.* FROM chat_sessions s JOIN tasks t ON t.id = s.task_id "
        "WHERE s.id = $1 AND s.task_id = $2 AND t.deleted_at IS NULL",
        _i64(int(sid), "chat session"), _i64(int(task_id), "task"))
    if row is None:
        await ensure_task(pool, task_id)
        raise ChatError(404, "chat session not found")
    return row


async def list_sessions(pool: Any, task_id: int, running_id: int | None = None) -> dict:
    rows = await pool.fetch(_SESSION_SQL + " WHERE s.task_id = $1 ORDER BY s.id DESC", int(task_id))
    sessions = [session_dto(r, running_id) for r in rows]
    return {"sessions": sessions, "current": sessions[0]["id"] if sessions else None,
            "totals": {"input_tokens": sum(s["input_tokens"] for s in sessions),
                       "output_tokens": sum(s["output_tokens"] for s in sessions)}}


async def get_session(pool: Any, task_id: int, sid: int, running_id: int | None = None) -> dict:
    row = await pool.fetchrow(_SESSION_SQL + " WHERE s.id = $1 AND s.task_id = $2", int(sid), int(task_id))
    if row is None:
        raise ChatError(404, "chat session not found")
    return session_dto(row, running_id)


async def current_session_id(pool: Any, task_id: int) -> int | None:
    v = await pool.fetchval("SELECT max(id) FROM chat_sessions WHERE task_id = $1", int(task_id))
    return None if v is None else int(v)


# One statement allocates the next 1-based seq; a concurrent winner makes ours conflict, so we retry.
_NEW_SESSION = """
INSERT INTO chat_sessions (task_id, seq, title)
SELECT $1::bigint, COALESCE(MAX(seq), 0) + 1, $2::text FROM chat_sessions WHERE task_id = $1
ON CONFLICT (task_id, seq) DO NOTHING
RETURNING id
"""


def normalize_title(title: str | None, *, required: bool) -> str:
    t = (title or "").strip()
    if required and not t:
        raise ChatError(400, "Title must be 1 to 120 characters")
    if len(t) > MAX_TITLE:
        raise ChatError(400, "Title must be 1 to 120 characters")
    return clean(t)


async def create_session(pool: Any, task_id: int, title: str = "", running_id: int | None = None) -> dict:
    title = normalize_title(title, required=False)
    for attempt in range(60):
        try:
            sid = await pool.fetchval(_NEW_SESSION, int(task_id), title)
        except asyncpg.UniqueViolationError:
            sid = None
        if sid is not None:
            return await get_session(pool, task_id, int(sid), running_id)
        await asyncio.sleep(random.uniform(0, 0.004) * (attempt + 1))
    raise ChatError(503, "Could not allocate a session number; try again")


async def rename_session(pool: Any, task_id: int, sid: int, title: str, running_id: int | None = None) -> dict:
    title = normalize_title(title, required=True)
    await require_session(pool, task_id, sid)
    await pool.execute("UPDATE chat_sessions SET title = $3 WHERE id = $1 AND task_id = $2", int(sid), int(task_id), title)
    return await get_session(pool, task_id, sid, running_id)


async def delete_session(pool: Any, task_id: int, sid: int, running_id: int | None = None) -> None:
    await require_session(pool, task_id, sid)
    if running_id is not None and int(sid) == running_id:
        raise ChatError(409, "This session is running; stop it first")
    await pool.execute("DELETE FROM chat_sessions WHERE id = $1 AND task_id = $2", int(sid), int(task_id))


# ------------------------------------------------------------------ messages
_NEW_USER_ROW = """
INSERT INTO chat_messages (session_id, task_id, turn, kind, summary, detail, metadata)
SELECT $1::bigint, $2::bigint, COALESCE(MAX(turn), 0) + 1, 'user', $3::text, $4::text, $5::jsonb
FROM chat_messages WHERE session_id = $1
RETURNING id, turn
"""

_NEW_ROW = """
INSERT INTO chat_messages (session_id, task_id, turn, step, kind, tool_name, tool_use_id, is_error,
                           summary, detail, metadata, input_tokens, output_tokens)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12, $13)
RETURNING id
"""


async def add_message(conn: Any, session_id: int, task_id: int, turn: int, kind: str, *, step: int | None = None,
                      tool_name: str = "", tool_use_id: str = "", is_error: bool = False,
                      summary: str | None = None, detail: str = "", metadata: Any = None,
                      input_tokens: int = 0, output_tokens: int = 0) -> int:
    """Insert one row (`conn` is a connection or a pool); `summary` defaults to the first line of `detail`."""
    assert kind in KINDS, kind
    detail = clean(detail)
    return int(await conn.fetchval(
        _NEW_ROW, int(session_id), int(task_id), int(turn), step, kind, clean(tool_name), clean(tool_use_id),
        bool(is_error), clean(first_line(detail) if summary is None else summary)[:200], detail, _dump(metadata),
        int(input_tokens), int(output_tokens)))


async def add_user_message(pool: Any, task_id: int, session_id: int, raw_text: str, llm_text: str,
                           mentions: list[dict] | None = None) -> tuple[int, int]:
    """Persist the user row that starts a turn and set the session title if it has none. -> (message_id, turn)."""
    raw = clean(raw_text)
    meta = {"llm_text": llm_text, "mentions": mentions} if mentions else None
    async with pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(_NEW_USER_ROW, int(session_id), int(task_id), first_line(raw), raw, _dump(meta))
        await conn.execute(
            "UPDATE chat_sessions SET title = CASE WHEN title = '' THEN $2::text ELSE title END, updated_at = now() "
            "WHERE id = $1", int(session_id), title_from(raw))
    return int(row["id"]), int(row["turn"])


async def close_dangling_tool_uses(conn: Any, session_id: int, task_id: int, turn: int,
                                   note: str = INTERRUPTED_TEXT) -> int:
    """Write an error tool_result for every tool_use of the turn that has none. -> number of rows written."""
    rows = await conn.fetch(
        "SELECT tu.step, tu.tool_name, tu.tool_use_id FROM chat_messages tu "
        "WHERE tu.session_id = $1 AND tu.turn = $2 AND tu.kind = 'tool_use' AND NOT EXISTS ("
        "  SELECT 1 FROM chat_messages tr WHERE tr.session_id = tu.session_id AND tr.turn = tu.turn "
        "  AND tr.kind = 'tool_result' AND tr.tool_use_id = tu.tool_use_id) ORDER BY tu.id", int(session_id), int(turn))
    for r in rows:
        await add_message(conn, session_id, task_id, turn, "tool_result", step=r["step"], tool_name=r["tool_name"],
                          tool_use_id=r["tool_use_id"], is_error=True, detail=note)
    return len(rows)


async def list_messages(pool: Any, task_id: int, sid: int, after_id: int | None = None,
                        before_id: int | None = None, limit: int | None = None) -> dict:
    """Pages of ChatMessage DTOs, always ascending.

    after_id=N     -> rows newer than N (default limit 500); has_more = more rows after the page
    before_id=N    -> the page just older than N (default limit 200); has_more = older rows exist
    neither        -> the latest page (limit 200); has_more = older rows exist
    """
    if after_id is not None and before_id is not None:
        raise ChatError(400, "Use either after_id or before_id, not both")
    await require_session(pool, task_id, sid)
    sid = int(sid)
    if after_id is not None:
        after_id = min(max(0, int(after_id)), INT64_MAX)
        n = max(1, min(limit or 500, 1000))
        rows = await pool.fetch(f"SELECT {_MSG_COLS} FROM chat_messages WHERE session_id = $1 AND id > $2 "
                                f"ORDER BY id LIMIT $3", sid, after_id, n + 1)
        more = len(rows) > n
        rows = rows[:n]
        last = str(rows[-1]["id"]) if rows else str(after_id)
    else:
        n = max(1, min(limit or 200, 1000))
        cond, args = (("AND id < $2", [sid, min(max(0, int(before_id)), INT64_MAX)])
                      if before_id is not None else ("", [sid]))
        rows = await pool.fetch(f"SELECT {_MSG_COLS} FROM chat_messages WHERE session_id = $1 {cond} "
                                f"ORDER BY id DESC LIMIT ${len(args) + 1}", *args, n + 1)
        more = len(rows) > n
        rows = list(reversed(rows[:n]))
        last = str(rows[-1]["id"]) if rows else "0"
    return {"messages": [message_dto(r) for r in rows], "has_more": more, "last_id": last}


async def get_message(pool: Any, task_id: int, sid: int, mid: int) -> dict:
    """One full (never truncated) ChatMessage."""
    await require_session(pool, task_id, sid)
    r = await pool.fetchrow("SELECT *, false AS detail_truncated FROM chat_messages WHERE id = $1 AND session_id = $2",
                            _i64(int(mid), "message"), int(sid))
    if r is None:
        raise ChatError(404, "message not found")
    return message_dto(r)


async def task_stats(pool: Any, task_id: int) -> dict:
    """Counters for the system prompt: runs, LLM steps, tool calls (task_events) and findings."""
    e = await pool.fetchrow(
        "SELECT count(DISTINCT run_no) AS runs, count(*) FILTER (WHERE kind = 'llm') AS steps, "
        "count(*) FILTER (WHERE kind = 'tool_call') AS tool_calls FROM task_events WHERE task_id = $1", int(task_id))
    findings = await pool.fetchval("SELECT count(*) FROM task_findings WHERE task_id = $1", int(task_id))
    return {"runs": int(e["runs"]), "steps": int(e["steps"]), "tool_calls": int(e["tool_calls"]),
            "findings": int(findings)}


async def history_rows(pool: Any, session_id: int) -> list[asyncpg.Record]:
    """Rows needed to rebuild the LLM history (thinking, error and result rows are never replayed)."""
    return await pool.fetch(
        "SELECT id, turn, step, kind, tool_name, tool_use_id, is_error, detail, metadata FROM chat_messages "
        "WHERE session_id = $1 AND kind IN ('user', 'text', 'tool_use', 'tool_result') ORDER BY id", int(session_id))


# ------------------------------------------------------------------ LLM history
def chars(msgs: Sequence[dict]) -> int:
    n = 0
    for m in msgs:
        c = m["content"]
        if isinstance(c, str):
            n += len(c)
            continue
        for b in c:
            if b["type"] == "text":
                n += len(b["text"])
            elif b["type"] == "tool_use":
                n += len(b["name"]) + len(json.dumps(b["input"], ensure_ascii=False))
            elif b["type"] == "tool_result":
                n += len(b["content"])
    return n


def shrink_old_tool_results(messages: list[dict]) -> None:
    """In-turn safety net for a long tool loop: cut every tool_result except the newest message's to OLD_RESULT_CAP."""
    holders = [m for m in messages if isinstance(m["content"], list) and m["content"][0]["type"] == "tool_result"]
    for m in holders[:-1]:
        for b in m["content"]:
            c = b["content"]
            if isinstance(c, str) and len(c) > OLD_RESULT_CAP + len(TRUNC_MARK) + 1:
                b["content"] = c[:OLD_RESULT_CAP] + "\n" + TRUNC_MARK


def tool_use_ids(msgs: Sequence[dict]) -> set[str]:
    return {b["id"] for m in msgs if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_use"}


def _tool_input(row: Mapping) -> dict:
    v = _j(row.get("detail") or "{}")
    return v if isinstance(v, dict) else {}


def _result_block(tid: str, row: Mapping | None, cap: bool) -> dict:
    if row is None:  # the tool never reported back (crash, stop): a synthetic error result keeps the pairing valid
        return {"type": "tool_result", "tool_use_id": tid, "content": INTERRUPTED_TEXT, "is_error": True}
    text = row.get("detail") or ""
    if cap and len(text) > OLD_RESULT_CAP:
        text = text[:OLD_RESULT_CAP] + "\n" + TRUNC_MARK
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tid, "content": text if text.strip() else "(no output)"}
    if row.get("is_error"):
        block["is_error"] = True
    return block


def _build_turn(rows: Sequence[Mapping], user_text: str, cap_results: bool, seen_ids: set[str]) -> list[dict]:
    msgs: list[dict] = [{"role": "user", "content": user_text if user_text.strip() else "(empty message)"}]
    results: dict[str, list[Mapping]] = {}
    steps: dict[int, list[Mapping]] = {}
    for r in rows:
        if r["kind"] == "tool_result":
            results.setdefault(r.get("tool_use_id") or "", []).append(r)
        elif r["kind"] in ("text", "tool_use"):
            steps.setdefault(r.get("step") or 0, []).append(r)
    for group in steps.values():
        blocks: list[dict] = []
        used: list[tuple[str, str]] = []  # (id sent to the model, id stored in the row)
        for r in group:
            if r["kind"] == "text":
                if (r.get("detail") or "").strip():
                    blocks.append({"type": "text", "text": r["detail"]})
                continue
            stored = r.get("tool_use_id") or ""
            tid = stored if stored and stored not in seen_ids else f"toolu_row{r['id']}"  # ids must be unique
            seen_ids.add(tid)
            blocks.append({"type": "tool_use", "id": tid, "name": r.get("tool_name") or "unknown",
                           "input": _tool_input(r)})
            used.append((tid, stored))
        if not blocks:
            continue
        if msgs[-1]["role"] == "assistant":  # never two assistant messages in a row
            msgs[-1]["content"].extend(blocks)
        else:
            msgs.append({"role": "assistant", "content": blocks})
        if used:
            content = []
            for tid, stored in used:
                pending = results.get(stored)
                content.append(_result_block(tid, pending.pop(0) if pending else None, cap_results))
            msgs.append({"role": "user", "content": content})
    return msgs


def build_history(rows: Sequence[Mapping], now_user_text: str | None = None,
                  context_chars: int | None = None) -> list[dict]:
    """Rebuild the Anthropic-style message list of a session from its stored rows.

    `rows` are all rows of the session; the last turn is the current one (its `user` row was persisted before
    the turn started) and its user message is `now_user_text` when given. Per turn: the user message
    (`metadata.llm_text` for the current and previous turn, the raw text for older ones), then per step an
    assistant message (`text` + `tool_use` rows, never thinking) and the matching `tool_result` blocks.
    Repairs keep the list valid: a tool_use without a stored result gets an error result, a finished turn that
    does not end with an assistant message gets a closing text, empty text is dropped, empty output becomes
    "(no output)", tool_use ids are made unique. Budget: tool results of turns older than the last two are cut,
    and the oldest turns are dropped (with a marker) when the total exceeds CHAT_CONTEXT_CHARS.
    """
    budget = context_chars if context_chars is not None else env_int("CHAT_CONTEXT_CHARS", 400000)
    by_turn: dict[int, list[Mapping]] = {}
    for r in sorted(rows, key=lambda r: r["id"]):
        if r["kind"] in ("user", "text", "tool_use", "tool_result"):
            by_turn.setdefault(int(r["turn"]), []).append(r)
    turns = [by_turn[k] for k in sorted(by_turn)]
    if not turns:
        return [{"role": "user", "content": now_user_text}] if now_user_text and now_user_text.strip() else []
    seen: set[str] = set()
    built: list[list[dict]] = []
    for i, trows in enumerate(turns):
        current, recent = i == len(turns) - 1, i >= len(turns) - 2
        user = next((r for r in trows if r["kind"] == "user"), None)
        text = "(message unavailable)"
        if user is not None:
            meta = _j(user.get("metadata")) if recent else None
            llm_text = meta.get("llm_text") if isinstance(meta, dict) else None
            text = llm_text or user.get("detail") or ""
        if current and now_user_text is not None:
            text = now_user_text
        msgs = _build_turn(trows, text, not recent, seen)
        if not current and msgs[-1]["role"] == "user":
            msgs.append({"role": "assistant", "content": [{"type": "text", "text": CLOSING_TEXT}]})
        built.append(msgs)
    sizes = [chars(m) for m in built]
    start = 0
    while start < len(built) - 1 and sum(sizes[start:]) > budget:
        start += 1
    out = [m for t in built[start:] for m in t]
    if start and out:
        out[0]["content"] = f"{OMITTED_MARK}\n\n{out[0]['content']}"
    return out
