"""Small data builders for the chat tests (direct SQL / service calls; every row hangs off a tracked task)."""
from __future__ import annotations

from typing import Any

from app.tasks import service as svc


async def new_task(pool: Any, name: str = "chat test", start: bool = False) -> int:
    t = await svc.create_task(pool, name, "", "chat test goal", start=start)  # tracked + cleaned up by conftest
    return int(t["id"])


async def add_fact(pool: Any, tid: int, summary: str, detail: str = "", status: str = "confirmed") -> int:
    return await pool.fetchval("INSERT INTO task_facts (task_id, summary, detail, status) VALUES ($1,$2,$3,$4) "
                               "RETURNING id", tid, summary, detail, status)


async def add_finding(pool: Any, tid: int, name: str, severity: str = "low", summary: str = "s",
                      vulnclass: str = "vc", evidence: str = "", report: str = "") -> int:
    return await pool.fetchval(
        "INSERT INTO task_findings (task_id, vulnclass, name, severity, summary, evidence, report) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id", tid, vulnclass, name, severity, summary, evidence, report)


async def add_asset(pool: Any, tid: int, type_: str, value: str, tested: bool = False, attrs: str = "{}") -> int:
    return await pool.fetchval(
        "INSERT INTO task_assets (task_id, type, value, attrs, tested) VALUES ($1,$2,$3,$4::jsonb,$5) RETURNING id",
        tid, type_, value, attrs, tested)


async def add_call(pool: Any, tid: int, tool: str, args: Any, output: Any = "ok", ok: bool = True,
                   run_no: int | None = 1, step: int | None = 1, error: str | None = None) -> int:
    res = {"ok": ok, "output": output if ok else None, "error": None if ok else (error or "failed")}
    return int((await svc.add_event(pool, tid, "tool_call", tool, args, res, run_no, step))["id"])


async def add_llm(pool: Any, tid: int, run_no: int, step: int, text: str) -> int:
    out = {"text": text, "usage": {"input_tokens": 10, "output_tokens": 5}}
    return int((await svc.add_event(pool, tid, "llm", output=out, run_no=run_no, step=step))["id"])


async def count_events(pool: Any, tid: int) -> int:
    return await pool.fetchval("SELECT count(*) FROM task_events WHERE task_id=$1", tid)
