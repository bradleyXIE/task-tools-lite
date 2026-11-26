"""Review-chat turn engine (CONTRACT4): per-task busy slot, LLM/tool loop, stop, shutdown and crash recovery.

One user message starts one *turn*, owned by an `asyncio.Task` that belongs to the app, not to the HTTP request.
Only one turn can run per task (across all its chat sessions). The table `chat_messages` is written as the turn
progresses, one batch per LLM step, and every turn ends with exactly one `result` row. State lives in this
process, so the API must run as a single process (like the task runner).
"""
from __future__ import annotations

import asyncio
import importlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.chat import prompt, service
from app.runner.llm import LLMError
from app.tasks import service as task_svc

log = logging.getLogger("app.chat")

BUSY_MESSAGE = "The review agent is still working on the previous message"
NO_LLM_MESSAGE = "LLM is not configured (add an API key on the Settings page or set LLM_API_KEY)"
STEP_LIMIT_TEXT = "I reached the step limit for one message. Ask me to continue."
RESTART_NOTE = "Turn interrupted by a server restart"
_SECRETS = (re.compile(r"(?i)(x-api-key|authorization|api[_-]?key)\s*[:=]\s*\S+"),
            re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"), re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"))


class Busy(Exception):
    """A turn is already running for this task."""


class _TurnError(Exception):
    """A failure whose message is safe to show to the user as it is."""


@dataclass
class _Slot:
    task_id: int
    session_id: int
    started_at: str
    turn: int = 0
    runner: asyncio.Task | None = None
    started: bool = False        # the runner coroutine has begun, so cancel() will reach its handlers
    stopping: bool = False
    shutting_down: bool = False


@dataclass
class _Outcome:
    summary: str                 # completed | stopped | error | max_steps | interrupted
    is_error: bool = False
    detail: str = ""
    error: str = ""              # written as an `error` row before the result


@dataclass
class _Turn:
    pool: Any
    slot: _Slot
    step: int = 0
    in_tokens: int = 0
    out_tokens: int = 0
    outcome: _Outcome | None = None
    settled: bool = False

    async def add(self, kind: str, **kw: Any) -> int:
        s = self.slot
        return await service.add_message(self.pool, s.session_id, s.task_id, s.turn, kind, **kw)


_slots: dict[int, _Slot] = {}        # task_id -> the running turn
_start_locks: dict[int, asyncio.Lock] = {}


# ------------------------------------------------------------------ public state API
def llm_available() -> bool:
    from app import llmconf
    return llmconf.available()


def is_busy(task_id: int) -> bool:
    return int(task_id) in _slots


def running_session(task_id: int) -> int | None:
    slot = _slots.get(int(task_id))
    return slot.session_id if slot else None


def start_lock(task_id: int) -> asyncio.Lock:
    """Serialises 'pick or create the session, then start the turn' for one task (the slot is still the authority)."""
    return _start_locks.setdefault(int(task_id), asyncio.Lock())


def status(task_id: int) -> dict:
    """ChatStatus DTO. Never contains a key or a URL."""
    ok = llm_available()
    slot = _slots.get(int(task_id))
    from app import llmconf
    cfg = llmconf.current()
    return {"available": ok, "reason": None if ok else "No LLM API key is configured", "running": slot is not None,
            "session_id": str(slot.session_id) if slot else None, "started_at": slot.started_at if slot else None,
            "model": {"format": cfg["format"], "name": cfg["model"]} if ok else None}


async def start_turn(pool: Any, task_id: int, session_id: int, raw_text: str, llm_text: str,
                     mentions: list[dict] | None = None) -> int:
    """Reserve the task's busy slot, persist the user row and launch the turn. -> id of the user row.

    Raises `Busy` when a turn is running. The check and the reservation happen without an `await` in between,
    so two concurrent callers can never both win.
    """
    task_id = int(task_id)
    if task_id in _slots:
        raise Busy(BUSY_MESSAGE)
    slot = _Slot(task_id, int(session_id), datetime.now(UTC).isoformat())
    _slots[task_id] = slot
    try:
        message_id, slot.turn = await service.add_user_message(pool, task_id, session_id, raw_text, llm_text, mentions)
        slot.runner = asyncio.create_task(_run(pool, slot, llm_text), name=f"chat-turn-{task_id}")
    except BaseException:
        if _slots.get(task_id) is slot:
            del _slots[task_id]
        raise
    return message_id


def stop(task_id: int) -> str:
    """Ask the running turn to stop. -> "stopping" (a turn was running) or "idle"."""
    slot = _slots.get(int(task_id))
    if slot is None:
        return "idle"
    slot.stopping = True
    if slot.started and slot.runner is not None and not slot.runner.done():
        slot.runner.cancel()
    return "stopping"


async def shutdown() -> None:
    """Cancel every running turn and wait until each has written its result row."""
    slots = list(_slots.values())
    for s in slots:
        s.stopping = s.shutting_down = True
        if s.started and s.runner is not None and not s.runner.done():
            s.runner.cancel()
    runners = [s.runner for s in slots if s.runner is not None]
    if runners:
        await asyncio.wait(runners, timeout=30)


async def wait_idle(task_id: int, timeout: float = 30.0) -> bool:
    """Wait until no turn runs for the task (helper for tests and ops). -> True when idle."""
    slot = _slots.get(int(task_id))
    if slot is not None and slot.runner is not None:
        await asyncio.wait([slot.runner], timeout=timeout)
    return int(task_id) not in _slots


async def recover_interrupted(pool: Any, task_ids: list[int] | None = None) -> int:
    """Startup: close every session whose last row is not a `result`. Idempotent. -> sessions fixed.

    `task_ids` limits the scan to those tasks (tests); the application calls it without arguments.
    """
    last = await pool.fetch("SELECT DISTINCT ON (session_id) session_id, task_id, turn, kind FROM chat_messages "
                            "WHERE $1::bigint[] IS NULL OR task_id = ANY($1::bigint[]) ORDER BY session_id, id DESC",
                            None if task_ids is None else [int(i) for i in task_ids])
    fixed = 0
    for r in last:
        if r["kind"] == "result":
            continue
        slot = _slots.get(r["task_id"])
        if slot is not None and slot.session_id == r["session_id"]:
            continue  # a live turn of this process
        async with pool.acquire() as conn, conn.transaction():
            top = await conn.fetchval("SELECT kind FROM chat_messages WHERE session_id = $1 ORDER BY id DESC LIMIT 1",
                                      r["session_id"])
            if top is None or top == "result":
                continue
            await service.close_dangling_tool_uses(conn, r["session_id"], r["task_id"], r["turn"])
            await service.add_message(conn, r["session_id"], r["task_id"], r["turn"], "result", summary="interrupted",
                                      is_error=True, detail=RESTART_NOTE)
            await conn.execute("UPDATE chat_sessions SET updated_at = now() WHERE id = $1", r["session_id"])
            fixed += 1
    return fixed


# ------------------------------------------------------------------ the turn
def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _safe_error(e: BaseException) -> str:
    """Error text for a row: no keys or auth headers, at most 500 characters."""
    msg = str(e) if isinstance(e, (LLMError, task_svc.TaskError, _TurnError)) else f"{type(e).__name__}: {e}"
    from app import llmconf
    key = llmconf.current()["api_key"]
    if len(key) >= 6:
        msg = msg.replace(key, "***")
    for pat in _SECRETS:
        msg = pat.sub("***", msg)
    return msg.strip()[:500] or type(e).__name__


def _chat_tools() -> Any:
    """Backend-B's toolset, imported lazily so this module loads before (or without) it."""
    try:
        return importlib.import_module("app.chat.tools")
    except ModuleNotFoundError as e:
        if e.name != "app.chat.tools":
            raise
        raise _TurnError("The review toolset is not installed (app.chat.tools is missing)") from e


def _fresh_id(used: set[str], turn: int, step: int) -> str:
    n = len(used)
    while (tid := f"toolu_{turn}_{step}_{n}") in used:
        n += 1
    return tid


def _assistant_blocks(resp: Any, used_ids: set[str], turn: int, step: int) -> list[dict]:
    """The model's content blocks, ready to be replayed: thinking blocks are kept as they are (their signature
    must stay valid), empty text is dropped, and every tool_use gets a non-empty id that is unique in the session."""
    out: list[dict] = []
    for b in (resp.get("content") if isinstance(resp, dict) else None) or []:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind == "text":
            if str(b.get("text") or "").strip():
                out.append(b)
        elif kind in ("thinking", "redacted_thinking"):
            out.append(b)
        elif kind == "tool_use":
            tid = b.get("id")
            if not isinstance(tid, str) or not tid or tid in used_ids:
                tid = _fresh_id(used_ids, turn, step)
            used_ids.add(tid)
            args = b.get("input")
            out.append({**b, "id": tid, "name": str(b.get("name") or "unknown"),
                        "input": args if isinstance(args, dict) else {}})
    return out


async def _persist_step(t: _Turn, blocks: list[dict]) -> None:
    """One transaction per LLM step: a client never sees half of a step."""
    s = t.slot
    async with t.pool.acquire() as conn, conn.transaction():
        for b in blocks:
            kind = b["type"]
            if kind == "thinking" and str(b.get("thinking") or "").strip():
                await service.add_message(conn, s.session_id, s.task_id, s.turn, "thinking", step=t.step,
                                          detail=b["thinking"])
            elif kind == "text":
                await service.add_message(conn, s.session_id, s.task_id, s.turn, "text", step=t.step, detail=b["text"])
            elif kind == "tool_use":
                compact = json.dumps(b["input"], ensure_ascii=False, default=str, separators=(",", ":"))
                await service.add_message(
                    conn, s.session_id, s.task_id, s.turn, "tool_use", step=t.step, tool_name=b["name"],
                    tool_use_id=b["id"], summary=f"{b['name']} {compact}"[:200],
                    detail=json.dumps(b["input"], ensure_ascii=False, default=str, indent=2))


def _cap_text(text: str, cap: int) -> str:
    mark = "\n[output truncated]"
    return text if len(text) <= cap else text[: max(0, cap - len(mark))] + mark


async def _run_tool(t: _Turn, tools_mod: Any, block: dict) -> dict:
    """Execute one tool_use block, persist its tool_result row and return the tool_result block for the model."""
    name, tid = block["name"], block["id"]
    try:
        res = await tools_mod.execute_chat_tool(t.pool, t.slot.task_id, name, block["input"])
    except asyncio.CancelledError:
        raise
    except Exception as e:  # the toolset promises not to raise; never let a tool bug end the turn
        log.exception("chat tool %s raised", name)
        res = {"ok": False, "output": None, "error": f"Tool failed: {_safe_error(e)}"}
    ok = isinstance(res, dict) and bool(res.get("ok"))
    if ok:
        out = res.get("output")
        text = out if isinstance(out, str) else ("" if out is None else json.dumps(out, ensure_ascii=False, default=str))
    else:
        text = str(res.get("error") or "Tool failed") if isinstance(res, dict) else "Tool returned an invalid result"
    text = _cap_text(text, service.env_int("TOOL_OUTPUT_CAP", 20000))
    await t.add("tool_result", step=t.step, tool_name=name, tool_use_id=tid, is_error=not ok, detail=text)
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": tid, "content": text if text.strip() else "(no output)"}
    if not ok:
        result["is_error"] = True
    return result


async def _loop(t: _Turn, llm_text: str) -> None:
    """Run LLM steps until the model answers without tools, the step limit is hit, or an error/cancel happens."""
    from app.runner import llm  # the module object: tests replace `llm.call`

    pool, s = t.pool, t.slot
    tools_mod = _chat_tools()
    task = await task_svc.get_task(pool, s.task_id)
    tool_defs = tools_mod.chat_tool_defs()
    # Computed once and reused by every step: a changing prompt invalidates thinking-block signatures.
    system = prompt.build_system(task, await service.task_stats(pool, s.task_id), [d["name"] for d in tool_defs])
    rows = await service.history_rows(pool, s.session_id)
    messages = service.build_history(rows, llm_text)
    used_ids = {r["tool_use_id"] for r in rows if r["tool_use_id"]} | service.tool_use_ids(messages)
    max_steps = service.env_int("CHAT_MAX_STEPS", 25)
    max_tokens = service.env_int("CHAT_MAX_OUTPUT_TOKENS", 4096)
    budget = service.env_int("CHAT_CONTEXT_CHARS", 400000)

    for step in range(1, max_steps + 1):
        t.step = step
        if step > 1 and service.chars(messages) > budget:  # a long tool loop must not outgrow the context window
            service.shrink_old_tool_results(messages)
        resp = await llm.call(system, list(messages), tool_defs, max_tokens=max_tokens)
        usage = (resp.get("usage") if isinstance(resp, dict) else None) or {}
        t.in_tokens += _int(usage.get("input_tokens"))
        t.out_tokens += _int(usage.get("output_tokens"))
        blocks = _assistant_blocks(resp, used_ids, s.turn, step)
        await _persist_step(t, blocks)
        uses = [b for b in blocks if b["type"] == "tool_use"]
        if not uses:
            stop_reason = resp.get("stop_reason") if isinstance(resp, dict) else None
            if not any(b["type"] == "text" for b in blocks):
                raise _TurnError("The model returned an empty response" + (f" (stop reason: {stop_reason})"
                                                                           if stop_reason else ""))
            cut = "The answer was cut off at the output token limit (CHAT_MAX_OUTPUT_TOKENS)"
            t.outcome = _Outcome("completed", False, cut if stop_reason == "max_tokens" else "")
            return
        results = [await _run_tool(t, tools_mod, b) for b in uses]
        messages.append({"role": "assistant", "content": blocks})
        messages.append({"role": "user", "content": results})

    t.step = max_steps + 1
    await t.add("text", step=t.step, detail=STEP_LIMIT_TEXT)
    t.outcome = _Outcome("max_steps", True)


async def _settle(t: _Turn) -> None:
    """Write whatever is missing so the turn ends with exactly one `result` row (closing dangling tool_use rows)."""
    if t.settled:
        return
    t.settled = True
    o = t.outcome or _Outcome("error", True, "", "The turn ended unexpectedly")
    s = t.slot
    async with t.pool.acquire() as conn, conn.transaction():
        await service.close_dangling_tool_uses(conn, s.session_id, s.task_id, s.turn)
        if o.error:
            await service.add_message(conn, s.session_id, s.task_id, s.turn, "error", step=t.step or None,
                                      is_error=True, detail=o.error)
        await service.add_message(conn, s.session_id, s.task_id, s.turn, "result", summary=o.summary,
                                  is_error=o.is_error, detail=o.detail, input_tokens=t.in_tokens,
                                  output_tokens=t.out_tokens)
        await conn.execute("UPDATE chat_sessions SET updated_at = now() WHERE id = $1", s.session_id)


async def _run(pool: Any, slot: _Slot, llm_text: str) -> None:
    slot.started = True  # from here on cancel() lands inside the handlers below
    t = _Turn(pool, slot)
    try:
        try:
            if slot.stopping:  # stop/shutdown arrived before the first step
                raise asyncio.CancelledError
            await _loop(t, llm_text)
        except asyncio.CancelledError:
            t.outcome = _Outcome("stopped", False, "Server shutting down" if slot.shutting_down else "")
            raise
        except Exception as e:  # one failing turn must never take the app down
            log.exception("chat turn failed (task %s, session %s)", slot.task_id, slot.session_id)
            t.outcome = _Outcome("error", True, "", _safe_error(e))
    finally:
        try:
            await asyncio.shield(_settle(t))  # shielded: still writes the rows when cancelled
        except Exception:
            log.exception("could not settle chat turn (task %s, session %s)", slot.task_id, slot.session_id)
        finally:
            if _slots.get(slot.task_id) is slot:
                del _slots[slot.task_id]
