"""Seed ONE rich demo task into the isolated *_test database, for walking through the review chat.

Run from `backend/` with the venv python (DATABASE_URL must name a database that ends with "_test"; the script
refuses to run otherwise, before any connection is made):

    DATABASE_URL=postgresql://<user>:<password>@127.0.0.1:5440/tasktools_test \\
    DATA_DIR=<dir for task workdirs; default <repo>/data/demo> \\
    .venv/bin/python tests/support/seed_demo.py

It prints only the new task id. The task is built with the real service / registry code paths (goals, hints, facts,
findings, assets, goal reports, summary report, run_no/step on events, llm events with usage) except for the two
tool calls that would need a network or a shell (a failed `Bash` and a `WebFetch`), which are written as events
with realistic outputs. The task workdir (`$DATA_DIR/tasks/<id>/`) gets `notes.txt` and `response.html`.

Use the same DATA_DIR for the server that serves the chat (tests/support/fake_llm_server.py defaults to the same
directory), otherwise the file tools will not see the files. The default directory is separate from the real
`<repo>/data/tasks/*` workdirs on purpose: ids of the test database can collide with ids of the development database.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

REPO = Path(__file__).resolve().parents[3]
SCHEMA = Path(__file__).resolve().parents[2] / "app" / "db" / "schema.sql"

GOALS = [
    "Enumerate the reachable services of demo.test",
    "Collect the HTTP response headers of the landing page",
    "Find an exposed admin interface",
]

REPORT_PORTS = """## What I did
Tried `nmap`, which is not installed here, so I fell back to `curl` against the three common web ports.

| Port | Service | State |
| --- | --- | --- |
| 80 | http (nginx 1.18.0) | open |
| 443 | https | closed |
| 8080 | http-alt | filtered |

## Conclusion
Only port 80 is reachable on demo.test.
"""

REPORT_HEADERS = """## What I did
Requested the landing page with `curl -s -D - http://demo.test/` and compared the headers with a baseline.

| Header | Value | Assessment |
| --- | --- | --- |
| Server | nginx/1.18.0 | version disclosed |
| Content-Security-Policy | (missing) | weak |
| X-Frame-Options | (missing) | weak |
| Set-Cookie | session=demo; Path=/ | no HttpOnly / Secure flags |

## Conclusion
Three of four headers need attention.
"""

SUMMARY = """# Result of the demo assessment

Two of three goals were completed. The task was closed early with a partial result.

## Key results
- demo.test serves nginx/1.18.0 on port 80 only.
- The landing page lacks CSP and X-Frame-Options.
- No admin interface exists at /admin, /administrator or /wp-admin; /login is the public sign-in form.

## Limits
Brute forcing was out of scope (hint 2), so the third goal could not be proven.
"""

NOTES = """Recon notes (written by the agent)
- demo.test resolves to 203.0.113.10
- port 80 open (nginx/1.18.0), 443 closed, 8080 filtered
- login page at /login, no /admin
- TODO: check the cookie flags
"""

HTML = """<!doctype html>
<html>
<head><title>Demo site</title></head>
<body>
<h1>Demo site</h1>
<p>Welcome. <a href="/login">Sign in</a></p>
<form action="/login" method="post">
  <input name="username"><input name="password" type="password">
</form>
<!-- TODO: remove the debug endpoint /debug/status before launch -->
</body>
</html>
"""


def _db_name(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def _with_db(url: str, name: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, "/" + name, p.query, p.fragment))


async def seed(pool) -> dict:
    """Create the demo task through the service layer; returns the ids of everything it created."""
    from app.tasks import service as svc
    from app.tools.base import ToolContext

    t = await svc.create_task(
        pool, "Demo: assess demo.test", "Seeded demo task for the review chat (safe to delete).",
        "Assess http://demo.test for exposed admin interfaces and weak security headers.", 0, True, GOALS)
    tid = int(t["id"])
    try:
        wd = ToolContext(pool, tid).workdir()
        if any(wd.iterdir()):
            raise SystemExit(f"seed_demo: workdir {wd} is not empty; set DATA_DIR to an empty directory")
        return await _story(pool, tid, wd)
    except BaseException:
        await pool.execute("DELETE FROM tasks WHERE id=$1", tid)  # the half-built demo task, test database only
        raise


async def _story(pool, tid: int, wd: Path) -> dict:
    from app.tasks import service as svc
    from app.tools import registry

    goals = [int(g["id"]) for g in await svc.list_goals(pool, tid)]
    facts: list[int] = []
    findings: list[int] = []
    assets: list[int] = []

    async def llm(run: int, step: int, text: str, tokens: tuple[int, int]) -> None:
        await svc.add_event(pool, tid, "llm", output={"text": text, "usage": {
            "input_tokens": tokens[0], "output_tokens": tokens[1]}}, run_no=run, step=step)

    async def call(run: int, step: int, tool: str, **args):
        res = await registry.call_tool(pool, tool, args, tid, run, step)
        assert res["ok"], (tool, res)
        return res["output"]

    async def synthetic(run: int, step: int, tool: str, args: dict, output: str | None, error: str | None = None):
        res = {"ok": error is None, "output": output, "error": error}
        await svc.add_event(pool, tid, "tool_call", tool, args, res, run, step)

    # ---- run 1
    await llm(1, 1, "I will list the goals first, then check which services are reachable on demo.test.", (1840, 96))
    await call(1, 1, "list_goals")
    await llm(1, 2, "Port scan with nmap to see what is exposed.", (2210, 88))
    await synthetic(1, 2, "Bash", {"command": "nmap -Pn -p 80,443,8080 demo.test"}, None,
                    "bash: nmap: command not found [exit code 127]")
    await llm(1, 3, "nmap is not installed, so I will use curl to look at the landing page and save it.", (2490, 112))
    await synthetic(1, 3, "Bash", {"command": "curl -s -D - -o response.html http://demo.test/"},
                    "HTTP/1.1 200 OK\nServer: nginx/1.18.0\nContent-Type: text/html; charset=utf-8\n"
                    "Content-Length: 612\nSet-Cookie: session=demo; Path=/\n")
    await llm(1, 4, "The page is saved. Fetching it as Markdown to read the content.", (2930, 140))
    await synthetic(1, 4, "WebFetch", {"url": "http://demo.test/"}, "# Demo site\n\nWelcome. [Sign in](/login)\n")
    await llm(1, 5, "Recording the assets, a fact and my notes.", (3350, 210))
    out = await call(1, 5, "insert_assets", assets=[
        {"type": "root_domain", "domain": "demo.test"}, {"type": "ip", "ip": "203.0.113.10"},
        {"type": "service", "url": "http://demo.test/", "status_code": 200, "technologies": ["nginx 1.18.0"]},
        {"type": "endpoint", "url": "http://demo.test/login", "method": "get"}])
    assets = [int(r["id"]) for r in out["results"]]
    out = await call(1, 5, "record_fact", summary="demo.test serves nginx/1.18.0 on port 80; 443 is closed and 8080 "
                     "is filtered", detail="Observed with curl; nmap is not installed.", confidence="observed",
                     asset_ids=assets[:2])
    facts.append(int(out.split(": ")[1]))
    await synthetic(1, 5, "Write", {"file_path": "notes.txt", "content": NOTES}, f"Created notes.txt ({len(NOTES)} bytes)")
    await llm(1, 6, "Goals 1 and 2 are satisfied; proving them.", (3720, 260))
    await call(1, 6, "prove_goal", goal_id=goals[0], evidence="Only port 80 answered (nginx/1.18.0).",
               report=REPORT_PORTS)
    await call(1, 6, "prove_goal", goal_id=goals[1], evidence="Headers collected; CSP and X-Frame-Options missing.",
               report=REPORT_HEADERS)

    # ---- the user pauses the task, adds two hints and resumes it
    await svc.pause_task(pool, tid, "paused_by_user")
    pause_event = await pool.fetchval("SELECT max(id) FROM task_events WHERE task_id=$1", tid)
    await svc.add_hint(pool, tid, "Focus on /admin and /login style paths.")
    await svc.add_hint(pool, tid, "Do not brute force credentials.")
    await svc.resume_task(pool, tid)

    # ---- run 2
    await llm(2, 1, "New hints received: focus on admin paths and do not brute force. Checking untested assets.",
              (4100, 90))
    await call(2, 1, "list_untested_assets")
    await llm(2, 2, "Probing a few common admin paths with one request each.", (4480, 120))
    await synthetic(2, 2, "Bash", {"command": 'for p in admin administrator wp-admin login; do curl -s -o /dev/null '
                    '-w "%{http_code} $p\\n" http://demo.test/$p; done'},
                    "404 admin\n404 administrator\n404 wp-admin\n200 login\n")
    await llm(2, 3, "Only /login exists. Reading it.", (4800, 100))
    await synthetic(2, 3, "WebFetch", {"url": "http://demo.test/login"}, "# Sign in\n\nUsername and password form.\n")
    await llm(2, 4, "Recording the findings and facts.", (5200, 300))
    for summary in ("No admin interface at /admin, /administrator or /wp-admin (all return 404)",
                    "/login is the only authentication surface and is the public sign-in form"):
        out = await call(2, 4, "record_fact", summary=summary, confidence="observed")
        facts.append(int(out.split(": ")[1]))
    for kw in ({"vulnclass": "missing-security-headers", "name": "Missing CSP and X-Frame-Options", "severity": "medium",
                "summary": "The landing page sets neither Content-Security-Policy nor X-Frame-Options.",
                "evidence": "curl -sI http://demo.test/ shows neither header.", "asset_ids": [assets[2]]},
               {"vulnclass": "information-disclosure", "name": "Server version banner exposed", "severity": "low",
                "summary": "The Server header reveals nginx/1.18.0.", "evidence": "Server: nginx/1.18.0"}):
        out = await call(2, 4, "report_finding", **kw)
        findings.append(int(out.split("\n")[0].split(": ")[1]))
    await call(2, 4, "update_finding_report", finding_id=findings[0],
               report="## Impact\nClickjacking and script injection are easier without these headers.\n\n"
                      "## Fix\nSend `Content-Security-Policy` and `X-Frame-Options: DENY`.\n")
    await llm(2, 5, "The admin interface goal cannot be met within the rules, so I am closing the task with a "
              "partial result.", (5700, 380))
    await call(2, 5, "goal_met", reason="Partial: no admin interface found", report=SUMMARY)

    await _backdate(pool, tid, pause_event, goals, facts, findings, assets)
    (wd / "notes.txt").write_text(NOTES, encoding="utf-8")
    (wd / "response.html").write_text(HTML, encoding="utf-8")
    return {"task_id": tid, "goal_ids": goals, "fact_ids": facts, "finding_ids": findings, "asset_ids": assets}


async def _backdate(pool, tid: int, pause_event: int, goals, facts, findings, assets) -> None:
    """Spread the timeline over ~1 hour that ended 2 hours ago, so durations and times look real."""
    base = datetime.now(UTC) - timedelta(hours=3)
    ids = [r["id"] for r in await pool.fetch("SELECT id FROM task_events WHERE task_id=$1 ORDER BY id", tid)]
    stamps, t = [], base
    for i in ids:
        t += timedelta(seconds=41)
        if stamps and stamps[-1][0] == pause_event:
            t += timedelta(minutes=25)  # the pause between the two runs
        stamps.append((i, t))
    await pool.execute(
        "UPDATE task_events e SET created_at = v.ts FROM unnest($1::bigint[], $2::timestamptz[]) AS v(id, ts) "
        "WHERE e.id = v.id", [s[0] for s in stamps], [s[1] for s in stamps])

    async def stamp(table: str, col: str, rows: list[int], tool: str) -> None:
        evs = [r["created_at"] for r in await pool.fetch(
            "SELECT created_at FROM task_events WHERE task_id=$1 AND kind='tool_call' AND tool_name=$2 ORDER BY id",
            tid, tool)]
        for n, rid in enumerate(rows):
            await pool.execute(f"UPDATE {table} SET {col}=$1 WHERE id=$2", evs[min(n, len(evs) - 1)], rid)

    await stamp("task_facts", "created_at", facts, "record_fact")
    await stamp("task_findings", "created_at", findings, "report_finding")
    await stamp("task_assets", "created_at", assets, "insert_assets")
    await stamp("task_goals", "met_at", goals[:2], "prove_goal")
    first, last = stamps[0][1], stamps[-1][1]
    gap = timedelta(minutes=25)
    pause_ts = dict(stamps)[pause_event]
    await pool.execute("UPDATE task_goals SET created_at=$2 WHERE task_id=$1", tid, first)
    for n, r in enumerate(await pool.fetch("SELECT id FROM task_hints WHERE task_id=$1 ORDER BY id", tid), 1):
        await pool.execute("UPDATE task_hints SET created_at=$2 WHERE id=$1", r["id"], pause_ts + timedelta(minutes=n))
    await pool.execute(
        "UPDATE tasks SET created_at=$2, completed_at=$3, active_run_seconds=$4, deadline_at=NULL WHERE id=$1",
        tid, first - timedelta(minutes=1), last, int((last - first - gap).total_seconds()))


async def _ensure_database(url: str) -> None:
    import asyncpg

    name = _db_name(url)
    assert name.endswith("_test")
    admin = await asyncpg.connect(_with_db(url, "postgres"))
    try:
        if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", name):
            await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()


async def _run(url: str) -> int:
    import asyncpg

    from app.tools.registry import seed_builtin_tools

    await _ensure_database(url)
    pool = await asyncpg.create_pool(url, min_size=1, max_size=3)
    try:
        await pool.execute(SCHEMA.read_text())
        await seed_builtin_tools(pool)
        return (await seed(pool))["task_id"]
    finally:
        await pool.close()


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url or not _db_name(url).endswith("_test"):
        sys.exit("seed_demo: refusing to run: DATABASE_URL must name a database whose name ends with _test")
    os.environ.setdefault("DATA_DIR", str(REPO / "data" / "demo"))
    print(asyncio.run(_run(url)))


if __name__ == "__main__":
    main()
