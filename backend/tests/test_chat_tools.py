"""Review chat toolset (CONTRACT4): schemas, every read tool, argument validation, path guard, gating, caps."""
import asyncio
import json
import os
from pathlib import Path

import jsonschema
import pytest
from support import chat_data as D
from support.seed_demo import seed

from app.chat.tools import chat_tool_defs, execute_chat_tool
from app.tasks import service as svc
from app.tasks import views
from app.tools.base import ToolContext

OUTSIDE = "Path is outside the task working directory"
READ_TOOLS = ["get_task", "graph_overview", "list_goals", "list_findings", "list_facts", "node_detail", "list_assets",
              "get_task_report", "list_runs", "list_events", "get_event", "search_events", "list_hints"]
FILE_TOOLS = ["Read", "LS", "Glob", "Grep"]
CONTROL_TOOLS = ["add_task_hint", "set_goals", "pause_task", "resume_task"]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("CHAT_ALLOW_CONTROL", raising=False)
    monkeypatch.delenv("TOOL_OUTPUT_CAP", raising=False)


@pytest.fixture
async def demo(pool):
    return await seed(pool)  # the rich demo task of tests/support/seed_demo.py


async def call(pool, tid, name, **args):
    return await execute_chat_tool(pool, tid, name, args)


def ok(r):
    assert r["ok"] is True and r["error"] is None, r
    return r["output"]


def err(r):
    assert r["ok"] is False and r["output"] is None and isinstance(r["error"], str) and r["error"], r
    return r["error"]


def workdir(tid) -> Path:
    return ToolContext(None, tid).workdir().resolve()


def prop_names(node) -> set:
    out: set = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "properties" and isinstance(v, dict):
                out |= set(v)
            out |= prop_names(v)
    elif isinstance(node, list):
        for v in node:
            out |= prop_names(v)
    return out


# ------------------------------------------------------------------ definitions and gating
def test_tool_definitions_follow_the_contract():
    defs = chat_tool_defs()
    names = [d["name"] for d in defs]
    assert set(names) == set(READ_TOOLS + FILE_TOOLS + CONTROL_TOOLS) and len(names) == len(set(names))
    assert names[-4:] == CONTROL_TOOLS  # control tools come last
    for d in defs:
        assert set(d) == {"name", "description", "input_schema"}
        assert d["description"].isascii() and len(d["description"]) > 30
        schema = d["input_schema"]
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert "task_id" not in prop_names(schema), d["name"]  # the task is pinned, never a parameter
    for forbidden in ("Bash", "Write", "Edit", "MultiEdit", "WebFetch", "web_search", "spawn_task", "goal_met",
                      "prove_goal", "record_fact", "report_finding", "insert_assets", "shell_open", "list_tasks"):
        assert forbidden not in names
    by_name = {d["name"]: d for d in defs}
    for n in CONTROL_TOOLS:
        assert "explicitly asks" in by_name[n]["description"]
    defs[0]["input_schema"]["properties"]["tampered"] = {}  # callers get copies
    assert "tampered" not in chat_tool_defs()[0]["input_schema"]["properties"]


@pytest.mark.parametrize("value,enabled", [(None, True), ("1", True), ("", True), ("yes", True), ("0", False),
                                           ("false", False), (" OFF ", False), ("No", False)])
def test_control_tools_follow_the_env_at_call_time(monkeypatch, value, enabled):
    if value is None:
        monkeypatch.delenv("CHAT_ALLOW_CONTROL", raising=False)
    else:
        monkeypatch.setenv("CHAT_ALLOW_CONTROL", value)
    names = {d["name"] for d in chat_tool_defs()}
    assert set(READ_TOOLS + FILE_TOOLS) <= names
    assert (set(CONTROL_TOOLS) <= names) is enabled
    assert enabled or not (set(CONTROL_TOOLS) & names)


async def test_control_tools_refused_when_disabled(pool, monkeypatch):
    tid = await D.new_task(pool, start=True)
    monkeypatch.setenv("CHAT_ALLOW_CONTROL", "0")
    for name, args in [("add_task_hint", {"text": "x"}), ("set_goals", {"goals": ["g"]}), ("pause_task", {}),
                       ("resume_task", {})]:
        msg = err(await call(pool, tid, name, **args))
        assert "disabled" in msg and "CHAT_ALLOW_CONTROL" in msg
    assert await svc.list_hints(pool, tid) == [] and await svc.list_goals(pool, tid) == []
    assert (await svc.get_task(pool, tid))["status"] == "running"
    ok(await call(pool, tid, "get_task"))  # read tools are unaffected
    monkeypatch.setenv("CHAT_ALLOW_CONTROL", "1")  # read at call time: no restart needed
    assert ok(await call(pool, tid, "add_task_hint", text="x"))["text"] == "x"


async def test_control_tools_act_on_the_current_task_only(pool):
    tid, other = await D.new_task(pool, start=True), await D.new_task(pool, start=True)
    hint = ok(await call(pool, tid, "add_task_hint", text="look at /login"))
    assert hint["text"] == "look at /login" and hint["task_id"] == str(tid)
    assert [h["id"] for h in await svc.list_hints(pool, tid)] == [hint["id"]] and await svc.list_hints(pool, other) == []
    goals = ok(await call(pool, tid, "set_goals", goals=["first", "second"]))
    assert [g["text"] for g in goals] == ["first", "second"] and await svc.list_goals(pool, other) == []
    assert "Additional properties" in err(await call(pool, tid, "add_task_hint", text="x", task_id=other))
    assert await svc.list_hints(pool, other) == []
    paused = ok(await call(pool, tid, "pause_task"))
    assert (paused["status"], paused["paused"], paused["pause_reason"]) == ("paused", True, "paused_via_chat")
    assert (await svc.get_task(pool, other))["status"] == "running"
    assert "already paused" in err(await call(pool, tid, "pause_task"))
    assert ok(await call(pool, tid, "resume_task"))["status"] == "running"
    assert "not paused" in err(await call(pool, tid, "resume_task"))
    assert "hint text is required" in err(await call(pool, tid, "add_task_hint", text="   "))
    assert "invalid arguments" in err(await call(pool, tid, "set_goals", goals=[]))
    await svc.finish_task(pool, tid, "done", "finished")
    assert "already done" in err(await call(pool, tid, "pause_task"))
    assert "already done" in err(await call(pool, tid, "resume_task"))


# ------------------------------------------------------------------ read tools, happy paths
async def test_task_level_read_tools(pool, demo):
    tid = demo["task_id"]
    t = ok(await call(pool, tid, "get_task"))
    assert t["id"] == str(tid) and t["status"] == "done" and (t["goals_met"], t["goals_total"]) == (2, 3)
    assert t["summary_report"].startswith("# Result of the demo assessment")
    ov = ok(await call(pool, tid, "graph_overview"))
    assert ov["task"]["id"] == tid and len(ov["goals"]) == 3 and len(ov["hints"]) == 2
    assert ov["facts"]["total"] == 3 and ov["findings"]["total"] == 2 and ov["assets"]["total"] == 4
    runs = ok(await call(pool, tid, "list_runs"))
    assert [r["run_no"] for r in runs["runs"]] == [1, 2] and "sessions" not in runs
    assert runs["totals"]["steps"] == 11 and runs["totals"]["errors"] == 1 and runs["runs"][0]["errors"] == 1
    hints = ok(await call(pool, tid, "list_hints"))
    assert [h["text"] for h in hints] == ["Focus on /admin and /login style paths.", "Do not brute force credentials."]
    md = ok(await call(pool, tid, "get_task_report"))
    assert md.startswith("# Demo: assess demo.test") and "## Goals" in md and "| Port | Service | State |" in md


async def test_goal_tools_trim_long_reports_only_in_the_list(pool, demo):
    tid = demo["task_id"]
    goals = ok(await call(pool, tid, "list_goals"))
    assert [g["met"] for g in goals] == [True, True, False] and goals[0]["report"].startswith("## What I did")
    assert "report_truncated" not in goals[0]
    long_goal = int((await svc.add_goals(pool, tid, ["long one"]))[0]["id"])
    await svc.set_goal_met(pool, tid, long_goal, "e", "R" * 3000)
    listed = {g["id"]: g for g in ok(await call(pool, tid, "list_goals"))}[str(long_goal)]
    assert listed["report_truncated"] is True and len(listed["report"]) < 1700 and "goal_id" in listed["report"][-80:]
    one = ok(await call(pool, tid, "list_goals", goal_id=long_goal))
    assert len(one) == 1 and one[0]["report"] == "R" * 3000 and "report_truncated" not in one[0]
    assert "does not exist in this task" in err(await call(pool, tid, "list_goals", goal_id=999_999_999))
    other = await D.new_task(pool)
    other_goal = int((await svc.add_goals(pool, other, ["theirs"]))[0]["id"])
    assert "does not exist" in err(await call(pool, tid, "list_goals", goal_id=other_goal))


async def test_findings_facts_nodes_and_assets(pool, demo):
    tid, (f_new, f_old) = demo["task_id"], demo["finding_ids"][::-1]
    findings = ok(await call(pool, tid, "list_findings"))
    assert [f["id"] for f in findings] == [f_new, f_old] or [f["id"] for f in findings] == sorted([f_new, f_old], reverse=True)
    assert {"id", "vulnclass", "name", "severity", "summary", "status"} <= set(findings[0])
    assert not {"evidence", "report", "finding_id", "task_id"} & set(findings[0])
    detail = ok(await call(pool, tid, "node_detail", id=demo["finding_ids"][0], kind="finding"))
    assert detail["severity"] == "medium" and detail["evidence"].startswith("curl -sI") and "## Impact" in detail["report"]
    fact = ok(await call(pool, tid, "node_detail", id=str(demo["fact_ids"][0])))  # numeric strings are accepted
    assert fact["kind"] == "fact" and fact["detail"].startswith("Observed with curl")
    assert "not found" in err(await call(pool, tid, "node_detail", id=999_999_999))
    assert "not found" in err(await call(pool, tid, "node_detail", id=demo["fact_ids"][0], kind="finding"))

    page = ok(await call(pool, tid, "list_facts", limit=2))
    assert page["total"] == 3 and page["has_more"] is True and len(page["facts"]) == 2
    rest = ok(await call(pool, tid, "list_facts", before=page["next_before"]))
    assert [f["id"] for f in page["facts"] + rest["facts"]] == sorted(demo["fact_ids"], reverse=True)
    assert [f["id"] for f in ok(await call(pool, tid, "list_facts", q="ADMIN"))["facts"]] == [demo["fact_ids"][1]]

    every = ok(await call(pool, tid, "list_assets"))  # no dsl: everything
    assert every["count"] == 4 and [a["id"] for a in every["assets"]] == demo["asset_ids"]
    assert ok(await call(pool, tid, "list_assets", dsl="*"))["count"] == 4  # a lone * means "everything"
    assert ok(await call(pool, tid, "list_assets", type="ip"))["count"] == 1
    assert ok(await call(pool, tid, "list_assets", dsl="status_code>=200 AND technology=nginx"))["count"] == 1
    assert ok(await call(pool, tid, "list_assets", dsl="203.0.113"))["assets"][0]["type"] == "ip"
    assert ok(await call(pool, tid, "list_assets", limit=2, offset=3))["assets"][0]["id"] == demo["asset_ids"][3]
    assert [a["id"] for a in ok(await call(pool, tid, "list_assets", ids=demo["asset_ids"][:2]))["assets"]] == demo["asset_ids"][:2]
    assert ok(await call(pool, tid, "list_assets", id=demo["asset_ids"][3]))["assets"][0]["value"].endswith("/login")
    other = await D.new_task(pool)
    foreign = await D.add_asset(pool, other, "ip", "9.9.9.9")
    assert ok(await call(pool, tid, "list_assets", id=foreign))["count"] == 0  # other tasks are invisible


async def test_list_events_filters_and_paging(pool, demo):
    tid = demo["task_id"]
    allr = ok(await call(pool, tid, "list_events", limit=100))
    assert allr["total"] == 34 and len(allr["events"]) == 34 and allr["has_more"] is False
    assert allr["next_after_id"] is None
    row = allr["events"][0]
    assert set(row) == {"id", "run_no", "step", "kind", "tool_name", "ok", "summary"}
    ids = [e["id"] for e in allr["events"]]
    assert ids == sorted(ids)  # chronological

    run1 = ok(await call(pool, tid, "list_events", run_no=1, limit=100))
    assert {e["run_no"] for e in run1["events"]} == {1} and run1["total"] == len(run1["events"])
    step2 = ok(await call(pool, tid, "list_events", run_no=1, step=2))["events"]
    assert [(e["kind"], e["tool_name"], e["ok"]) for e in step2] == [("llm", "", True), ("tool_call", "Bash", False)]
    assert "command not found" in step2[1]["summary"] and "nmap" in step2[1]["summary"]
    assert step2[0]["summary"] == "Port scan with nmap to see what is exposed."
    bash = ok(await call(pool, tid, "list_events", kind="tool_call", tool_name="Bash"))["events"]
    assert len(bash) == 3 and [e["ok"] for e in bash] == [False, True, True]
    failed = ok(await call(pool, tid, "list_events", only_failed=True))
    assert [e["id"] for e in failed["events"]] == [step2[1]["id"]] and failed["total"] == 1
    assert ok(await call(pool, tid, "list_events", kind="status"))["total"] == 5
    assert ok(await call(pool, tid, "list_events", q="NGINX"))["total"] >= 3
    assert ok(await call(pool, tid, "list_events", q="no such text anywhere"))["events"] == []
    assert ok(await call(pool, tid, "list_events", only_failed="true", limit="3"))["total"] == 1  # coerced

    seen, cursor = [], 0
    for _ in range(10):
        page = ok(await call(pool, tid, "list_events", limit=5, after_id=cursor))
        seen += [e["id"] for e in page["events"]]
        assert page["total"] == 34
        if not page["has_more"]:
            break
        assert page["next_after_id"] == page["events"][-1]["id"] and len(page["events"]) == 5
        cursor = page["next_after_id"]
    assert seen == ids


async def test_get_event_returns_full_input_output_and_step_context(pool, demo):
    tid = demo["task_id"]
    failed = ok(await call(pool, tid, "list_events", only_failed=True))["events"][0]["id"]
    ev = ok(await call(pool, tid, "get_event", id=failed))
    assert (ev["kind"], ev["tool_name"], ev["run_no"], ev["step"], ev["ok"]) == ("tool_call", "Bash", 1, 2, False)
    assert ev["input"] == {"command": "nmap -Pn -p 80,443,8080 demo.test"}
    assert ev["output"]["error"].startswith("bash: nmap: command not found")
    assert ev["step_context"] == "Port scan with nmap to see what is exposed." and ev["truncated"] is False
    assert ev["created_at"]
    llm_id = ok(await call(pool, tid, "list_events", run_no=1, step=2))["events"][0]["id"]
    llm = ok(await call(pool, tid, "get_event", id=str(llm_id)))
    assert llm["kind"] == "llm" and llm["output"]["usage"] == {"input_tokens": 2210, "output_tokens": 88}
    assert "step_context" not in llm
    other = await D.new_task(pool)
    foreign = await D.add_call(pool, other, "Bash", {"command": "x"})
    for bad in (foreign, 999_999_999):
        assert err(await call(pool, tid, "get_event", id=bad)) == f"Event #{bad} does not exist in this task"


async def test_get_event_truncates_long_values(pool, monkeypatch):
    tid = await D.new_task(pool)
    big = await D.add_call(pool, tid, "Bash", {"command": "cat big"}, {"lines": ["line " * 40] * 200, "text": "t" * 40000})
    ev = ok(await call(pool, tid, "get_event", id=big))
    assert ev["truncated"] is True and ev["input"] == {"command": "cat big"}
    assert len(json.dumps(ev)) <= 20000
    assert "[field too long, truncated]" in json.dumps(ev["output"]) or "[array truncated" in json.dumps(ev["output"])
    small = ok(await call(pool, tid, "get_event", id=big, max_chars=800))
    assert small["truncated"] is True and len(json.dumps(small["output"])) < 2500
    tiny = await D.add_call(pool, tid, "Bash", {"command": "echo"}, "hi")
    assert ok(await call(pool, tid, "get_event", id=tiny, max_chars=500))["truncated"] is False
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "3000")  # the budget never exceeds what the output cap allows
    capped = ok(await call(pool, tid, "get_event", id=big, max_chars=50000))
    assert isinstance(capped, dict) and len(json.dumps(capped)) <= 3000 and capped["truncated"] is True


async def test_search_events(pool, demo):
    tid = demo["task_id"]
    res = ok(await call(pool, tid, "search_events", q="NMAP"))
    assert res["has_more"] is False and len(res["events"]) >= 4
    ids = [e["id"] for e in res["events"]]
    assert ids == sorted(ids)
    for e in res["events"]:
        assert set(e) == {"id", "run_no", "step", "kind", "tool_name", "ok", "match_in", "snippet"}
        assert e["match_in"] in ("tool_name", "input", "output") and "nmap" in e["snippet"].lower()
    bash = next(e for e in res["events"] if e["tool_name"] == "Bash")
    assert bash["ok"] is False and bash["match_in"] == "input" and "nmap" in bash["snippet"]
    assert {"llm", "tool_call"} <= {e["kind"] for e in res["events"]}  # reasoning text is searched too
    by_name = ok(await call(pool, tid, "search_events", q="webfetch"))["events"]
    assert len(by_name) == 2 and {e["match_in"] for e in by_name} == {"tool_name"}
    assert ok(await call(pool, tid, "search_events", q="%{http_code}"))["events"][0]["tool_name"] == "Bash"  # literal %
    assert ok(await call(pool, tid, "search_events", q="zzzz-nothing"))["events"] == []
    first = ok(await call(pool, tid, "search_events", q="nmap", limit=2))
    assert first["has_more"] is True and first["next_after_id"] == first["events"][-1]["id"]
    nxt = ok(await call(pool, tid, "search_events", q="nmap", after_id=first["next_after_id"]))
    assert [e["id"] for e in first["events"] + nxt["events"]] == ids
    assert "must not be blank" in err(await call(pool, tid, "search_events", q="   "))


# ------------------------------------------------------------------ argument validation
BAD_ARGS = [
    ("get_task", {"task_id": 1}), ("graph_overview", {"x": 1}), ("list_runs", {"run": 1}), ("list_hints", {"a": 1}),
    ("list_goals", {"goal_id": 0}), ("list_goals", {"goal_id": -3}), ("list_goals", {"goal_id": "abc"}),
    ("list_goals", {"goal_id": 2**63}), ("list_goals", {"goal_id": "9" * 40}), ("list_goals", {"goal_id": True}),
    ("list_facts", {"limit": 0}), ("list_facts", {"limit": 101}), ("list_facts", {"before": -1}),
    ("list_facts", {"before": 2**64}), ("list_facts", {"q": "x" * 201}), ("list_facts", {"limit": "many"}),
    ("node_detail", {}), ("node_detail", {"id": "abc"}), ("node_detail", {"id": 2**63}),
    ("node_detail", {"id": 1, "kind": "asset"}), ("node_detail", {"id": None}),
    ("list_assets", {"limit": 0}), ("list_assets", {"ids": [2**70]}), ("list_assets", {"ids": "1"}),
    ("list_assets", {"id": "x"}), ("list_assets", {"offset": -1}),
    ("get_task_report", {"offset": -1}), ("get_task_report", {"max_chars": 5}),
    ("list_events", {"run_no": 2**31}), ("list_events", {"limit": 500}), ("list_events", {"kind": "bogus"}),
    ("list_events", {"only_failed": "maybe"}), ("list_events", {"after_id": 2**63}), ("list_events", {"step": 0}),
    ("get_event", {}), ("get_event", {"id": 2**63}), ("get_event", {"id": "x1"}), ("get_event", {"id": True}),
    ("get_event", {"id": 1, "max_chars": 10}), ("get_event", {"id": [1]}),
    ("search_events", {}), ("search_events", {"q": ""}), ("search_events", {"q": "x", "limit": 51}),
    ("search_events", {"q": "x", "after_id": 2**63}), ("search_events", {"q": 5}),
    ("Read", {}), ("Read", {"file_path": 5}), ("Read", {"file_path": "a", "limit": 5000}),
    ("Read", {"file_path": "a", "offset": 0}), ("LS", {"path": ["x"]}), ("Glob", {}), ("Glob", {"pattern": ""}),
    ("Grep", {}), ("Grep", {"pattern": "x", "output_mode": "bogus"}), ("Grep", {"pattern": "x", "head_limit": -1}),
    ("Grep", {"pattern": "x" * 501}), ("Grep", {"pattern": "x", "-A": 51}),
    ("add_task_hint", {}), ("add_task_hint", {"text": ""}), ("add_task_hint", {"text": "x" * 4001}),
    ("set_goals", {"goals": "x"}), ("set_goals", {"goals": [""]}), ("set_goals", {"goals": ["x"] * 21}),
    ("pause_task", {"x": 1}), ("resume_task", {"task_id": 1}),
]


@pytest.mark.parametrize("name,args", BAD_ARGS, ids=[f"{n}-{i}" for i, (n, _) in enumerate(BAD_ARGS)])
async def test_bad_arguments_give_clean_errors(pool, name, args):
    tid = await D.new_task(pool)
    r = await execute_chat_tool(pool, tid, name, args)
    msg = err(r)
    assert msg.startswith("invalid arguments"), msg
    assert len(msg) < 700
    assert not any(w in msg for w in ("DataError", "Traceback", "asyncpg", "OverflowError"))


async def test_task_id_can_never_be_chosen_by_the_model(pool):
    tid, other = await D.new_task(pool), await D.new_task(pool)
    for name in READ_TOOLS + FILE_TOOLS + CONTROL_TOOLS:
        msg = err(await execute_chat_tool(pool, tid, name, {"task_id": other}))
        assert "Additional properties" in msg and "task_id" in msg, (name, msg)
    assert "Additional properties" in err(await call(pool, tid, "get_task", taskId=other))


async def test_forgiving_argument_spelling(pool, demo):
    tid = demo["task_id"]
    for args in ({"id": str(demo["fact_ids"][0])}, {"id": float(demo["fact_ids"][0])}, {"id": f" {demo['fact_ids'][0]} "}):
        assert ok(await call(pool, tid, "node_detail", **args))["id"] == demo["fact_ids"][0]
    assert ok(await call(pool, tid, "list_facts", limit="2", before="0"))["has_more"] is True
    assert ok(await call(pool, tid, "list_events", only_failed="TRUE"))["total"] == 1
    assert ok(await call(pool, tid, "list_assets", ids=[str(i) for i in demo["asset_ids"][:2]]))["count"] == 2


async def test_nul_bytes_and_non_dict_arguments(pool):
    tid = await D.new_task(pool)
    assert "NUL" in err(await call(pool, tid, "add_task_hint", text="a\x00b"))
    assert "NUL" in err(await call(pool, tid, "Grep", pattern="a\x00b"))
    assert "NUL" in err(await call(pool, tid, "search_events", q="a\x00b"))
    assert err(await call(pool, tid, "Read", file_path="a\x00b")) == OUTSIDE
    assert "expected a JSON object" in err(await execute_chat_tool(pool, tid, "get_task", ["x"]))
    assert ok(await execute_chat_tool(pool, tid, "get_task", None))["id"] == str(tid)


# ------------------------------------------------------------------ files: the path guard
@pytest.fixture
def sandbox(tmp_path):
    """A workdir with files, plus a secret outside it and symlinks pointing out of (and inside) the workdir."""
    def build(tid, fifo=False, big=False):
        wd = workdir(tid)
        (wd / "sub" / "deep").mkdir(parents=True)
        (wd / "notes.txt").write_text("hello\nworld\n")
        (wd / "sub" / "a.html").write_text("<html>\n<!-- token=abc123 -->\n</html>\n")
        (wd / "sub" / "deep" / "b.txt").write_text("deep hello\n")
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("TOPSECRET-VALUE\n")
        (wd / "link_file").symlink_to(outside / "secret.txt")
        (wd / "link_dir").symlink_to(outside, target_is_directory=True)
        (wd / "inner_link").symlink_to(wd / "notes.txt")
        (wd / "dangling").symlink_to(wd / "does-not-exist")
        if fifo:
            os.mkfifo(wd / "pipe")  # reading a FIFO would block forever
        if big:
            (wd / "big.bin").touch()
            os.truncate(wd / "big.bin", 11 * 1024 * 1024)  # sparse
        return wd, outside
    return build


PATH_ESCAPES = [
    "../x", "..", "../", "../../etc/passwd", "sub/../../x", "sub/../notes.txt", "..\\secret.txt", "a/../../b",
    "/etc/passwd", "/", "/tmp", "~", "~/x", "~root/.ssh/id_rsa", "link_file", "link_dir", "link_dir/secret.txt",
    "link_dir/../x", "a\x00b", "notes.txt\x00.png",
]
PATTERN_ESCAPES = ["../*", "../../**", "/etc/*", "~/*", "sub/../../*", "!../x", "{..,sub}/*", "C:\\Windows\\*", "a/..\\b",
                   "\x00", "/", "**/../*"]


@pytest.mark.parametrize("bad", PATH_ESCAPES, ids=[repr(p) for p in PATH_ESCAPES])
async def test_path_arguments_cannot_leave_the_workdir(pool, sandbox, tmp_path, bad):
    tid = await D.new_task(pool)
    _wd, outside = sandbox(tid)
    for name, args in [("Read", {"file_path": bad}), ("LS", {"path": bad}), ("Glob", {"pattern": "*", "path": bad}),
                       ("Grep", {"pattern": "TOPSECRET", "path": bad})]:
        assert err(await call(pool, tid, name, **args)) == OUTSIDE, (name, bad)
    absolute = str(outside / "secret.txt")
    assert err(await call(pool, tid, "Read", file_path=absolute)) == OUTSIDE
    assert err(await call(pool, tid, "Grep", pattern="TOP", path=str(outside))) == OUTSIDE


@pytest.mark.parametrize("bad", PATTERN_ESCAPES, ids=[repr(p) for p in PATTERN_ESCAPES])
async def test_glob_patterns_cannot_escape(pool, sandbox, bad):
    tid = await D.new_task(pool)
    sandbox(tid)
    assert err(await call(pool, tid, "Glob", pattern=bad)) == OUTSIDE
    if bad != "!../x" and "\x00" not in bad:
        assert err(await call(pool, tid, "Grep", pattern="x", glob=bad)) == OUTSIDE


async def test_sibling_directories_and_symlinked_data_dirs(pool, sandbox, tmp_path, monkeypatch):
    tid = await D.new_task(pool)
    wd, _ = sandbox(tid)
    sibling = Path(str(wd) + "0")  # shares the string prefix of the workdir, but is another task's directory
    sibling.mkdir()
    (sibling / "secret.txt").write_text("OTHER-TASK-SECRET")
    for path in (str(sibling / "secret.txt"), str(sibling), "../" + sibling.name + "/secret.txt"):
        assert err(await call(pool, tid, "Read", file_path=path)) == OUTSIDE
        assert err(await call(pool, tid, "Grep", pattern="SECRET", path=path)) == OUTSIDE
    real_data = tmp_path / "data"
    alias = tmp_path / "data-alias"
    alias.symlink_to(real_data, target_is_directory=True)
    monkeypatch.setenv("DATA_DIR", str(alias))  # the workdir is now reached through a symlink
    via_alias = alias / "tasks" / str(tid) / "notes.txt"
    assert ok(await call(pool, tid, "Read", file_path=str(via_alias))).startswith("     1\thello")
    assert ok(await call(pool, tid, "Read", file_path="notes.txt")).startswith("     1\thello")
    assert ok(await call(pool, tid, "Grep", pattern="hello", path=str(alias / "tasks" / str(tid)))).startswith("notes.txt")
    assert err(await call(pool, tid, "Read", file_path=str(alias / "tasks" / "1" / "x"))) == OUTSIDE


async def test_glob_pattern_work_is_bounded(pool, sandbox):
    tid = await D.new_task(pool)
    sandbox(tid)
    assert "too many ** segments" in err(await call(pool, tid, "Glob", pattern="/".join(["**"] * 30) + "/x"))
    assert ok(await call(pool, tid, "Glob", pattern="**/deep/**/*.txt")) == "sub/deep/b.txt\n"


async def test_allowed_paths_and_error_texts(pool, sandbox):
    tid = await D.new_task(pool)
    wd, _ = sandbox(tid)
    assert ok(await call(pool, tid, "Read", file_path="notes.txt")).startswith("     1\thello\n     2\tworld\n")
    assert ok(await call(pool, tid, "Read", file_path="./sub/deep/b.txt")).startswith("     1\tdeep hello")
    assert ok(await call(pool, tid, "Read", file_path=str(wd / "notes.txt"))).startswith("     1\thello")
    assert ok(await call(pool, tid, "Read", file_path=str(wd) + "/./sub/./deep/b.txt")).startswith("     1\tdeep")
    assert ok(await call(pool, tid, "Read", file_path="inner_link")).startswith("     1\thello")  # symlink inside is fine
    assert ok(await call(pool, tid, "Read", file_path="notes.txt", offset=2, limit=1)) == "     2\tworld\n"
    ls = ok(await call(pool, tid, "LS"))
    assert ls.splitlines()[0] in ("sub/", "link_dir/") and "notes.txt\t12 bytes" in ls
    assert ok(await call(pool, tid, "LS", path="sub")).startswith("deep/\na.html")
    assert ok(await call(pool, tid, "LS", path=".")) == ls and ok(await call(pool, tid, "LS", path="")) == ls
    for name, args, text in [("Read", {"file_path": "missing.txt"}, "No such file or directory: missing.txt"),
                             ("Read", {"file_path": "sub"}, "sub is a directory, not a file"),
                             ("Read", {"file_path": "dangling"}, "No such file or directory"),
                             ("LS", {"path": "notes.txt"}, "notes.txt is not a directory"),
                             ("LS", {"path": "nope"}, "No such file or directory: nope"),
                             ("Glob", {"pattern": "*", "path": "notes.txt"}, "notes.txt is not a directory"),
                             ("Grep", {"pattern": "x", "path": "nope"}, "No such file or directory: nope")]:
        msg = err(await call(pool, tid, name, **args))
        assert text in msg and str(wd) not in msg and str(wd.parent) not in msg, msg


async def test_glob_and_grep_do_not_follow_symlinks_or_special_files(pool, sandbox):
    tid = await D.new_task(pool)
    sandbox(tid, fifo=True, big=True)
    assert err(await call(pool, tid, "Read", file_path="pipe")) == "pipe is not a regular file"
    assert "too large to read" in err(await call(pool, tid, "Read", file_path="big.bin"))
    glob = ok(await asyncio.wait_for(call(pool, tid, "Glob", pattern="**/*"), 10)).splitlines()
    assert sorted(glob) == ["big.bin", "notes.txt", "sub/a.html", "sub/deep/b.txt"]  # no links, no pipe
    hit = ok(await asyncio.wait_for(call(pool, tid, "Grep", pattern="TOPSECRET"), 10))
    assert hit.startswith("No matches found") and "TOPSECRET" not in hit and "1 file(s) over 8 MiB skipped" in hit
    assert ok(await call(pool, tid, "Grep", pattern="hello", output_mode="count")).splitlines()[:2] == [
        "notes.txt: 1", "sub/deep/b.txt: 1"]
    assert "TOPSECRET" not in ok(await call(pool, tid, "Grep", pattern=".*", output_mode="content"))
    assert "link_dir/" in ok(await call(pool, tid, "LS"))  # listing a link is harmless; entering it is not
    assert err(await call(pool, tid, "LS", path="link_dir")) == OUTSIDE


async def test_glob_and_grep_behaviour(pool, sandbox):
    tid = await D.new_task(pool)
    wd, _ = sandbox(tid)
    (wd / "node_modules").mkdir()
    (wd / "node_modules" / "skipped.txt").write_text("hello\n")
    (wd / "page.html").write_text("alpha\nbeta\ngamma\n")
    assert ok(await call(pool, tid, "Glob", pattern="**/*.html")).splitlines() in (["sub/a.html", "page.html"], ["page.html", "sub/a.html"])
    assert sorted(ok(await call(pool, tid, "Glob", pattern="*.txt")).splitlines()) == ["notes.txt", "sub/deep/b.txt"]
    assert ok(await call(pool, tid, "Glob", pattern="*.txt", path="sub")).splitlines() == ["sub/deep/b.txt"]
    assert ok(await call(pool, tid, "Glob", pattern="*.zzz")) == "No files found"
    assert ok(await call(pool, tid, "Grep", pattern="hello")).splitlines() == ["notes.txt", "sub/deep/b.txt"]
    assert ok(await call(pool, tid, "Grep", pattern="HELLO", **{"-i": True}, output_mode="count")).splitlines() == [
        "notes.txt: 1", "sub/deep/b.txt: 1"]
    content = ok(await call(pool, tid, "Grep", pattern="beta", output_mode="content", **{"-C": 1}))
    assert content == "page.html-1-alpha\npage.html:2:beta\npage.html-3-gamma\n"
    assert ok(await call(pool, tid, "Grep", pattern="beta", output_mode="content", **{"-n": False})) == "page.html:beta\n"
    assert ok(await call(pool, tid, "Grep", pattern="token", glob="*.html", output_mode="content")) == \
        "sub/a.html:2:<!-- token=abc123 -->\n"
    assert ok(await call(pool, tid, "Grep", pattern="token", glob="**/*.html")).strip() == "sub/a.html"
    assert ok(await call(pool, tid, "Grep", pattern="token", type="html")).strip() == "sub/a.html"
    assert ok(await call(pool, tid, "Grep", pattern="token", path="sub/a.html", output_mode="content")) == \
        "sub/a.html:2:<!-- token=abc123 -->\n"
    assert ok(await call(pool, tid, "Grep", pattern="alpha.beta", multiline=True)).strip() == "page.html"
    assert ok(await call(pool, tid, "Grep", pattern="nomatch")) == "No matches found"
    assert "invalid regex" in err(await call(pool, tid, "Grep", pattern="("))
    paged = ok(await call(pool, tid, "Grep", pattern="hello|alpha", head_limit=1))
    assert paged.startswith("notes.txt\n") and "more result(s)" in paged
    assert ok(await call(pool, tid, "Grep", pattern="hello|alpha", head_limit=1, offset=1)).startswith("page.html\n")


# ------------------------------------------------------------------ read tools never write events; caps; no raising
async def test_read_tools_write_no_task_events(pool, demo, sandbox):
    tid = demo["task_id"]
    wd, _ = sandbox(tid)
    before = await D.count_events(pool, tid)
    first_event = ok(await call(pool, tid, "list_events", limit=1))["events"][0]["id"]
    calls = [("get_task", {}), ("graph_overview", {}), ("list_goals", {}), ("list_findings", {}), ("list_facts", {}),
             ("node_detail", {"id": demo["fact_ids"][0]}), ("list_assets", {}), ("get_task_report", {}),
             ("list_runs", {}), ("list_hints", {}), ("list_events", {}), ("get_event", {"id": first_event}),
             ("search_events", {"q": "nmap"}), ("Read", {"file_path": "notes.txt"}), ("LS", {}),
             ("Glob", {"pattern": "**/*"}), ("Grep", {"pattern": "hello"}), ("Read", {"file_path": "/etc/passwd"}),
             ("get_event", {"id": 2**63}), ("nope", {})]
    for name, args in calls:
        await execute_chat_tool(pool, tid, name, args)
    assert await D.count_events(pool, tid) == before
    assert wd.exists()


async def test_output_is_capped_at_tool_output_cap(pool, sandbox, monkeypatch, demo):
    tid = demo["task_id"]
    wd, _ = sandbox(tid)
    (wd / "long.txt").write_text("".join(f"line {i} " + "x" * 40 + "\n" for i in range(2000)))
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "500")
    out = ok(await call(pool, tid, "Read", file_path="long.txt"))
    assert isinstance(out, str) and len(out) <= 500 and "truncated" in out[-200:] and out.startswith("     1\tline 0")
    big = ok(await call(pool, tid, "graph_overview"))  # structured output over the cap becomes a capped string
    assert isinstance(big, str) and len(big) <= 500 and "truncated" in big[-200:]
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "100000")
    assert isinstance(ok(await call(pool, tid, "graph_overview")), dict)  # under the cap: the object itself
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "40")  # absurdly small caps still hold
    assert len(ok(await call(pool, tid, "Read", file_path="long.txt"))) <= 40
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "garbage")  # bad values fall back to the default
    assert ok(await call(pool, tid, "Read", file_path="long.txt")).startswith("     1\tline 0")


async def test_event_lists_shrink_to_fit_the_cap_and_stay_pageable(pool, monkeypatch):
    tid = await D.new_task(pool)
    ids = [await D.add_call(pool, tid, "Bash", {"command": f"echo {i} " + "a" * 150}, "out " + "b" * 150, True, 1, i + 1)
           for i in range(100)]
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "6000")
    seen, cursor = [], 0
    for _ in range(40):
        page = ok(await call(pool, tid, "list_events", kind="tool_call", limit=100, after_id=cursor))
        assert isinstance(page, dict) and len(json.dumps(page)) <= 6000 and page["total"] == 100
        seen += [e["id"] for e in page["events"]]
        if not page["has_more"]:
            break
        assert page["truncated"] is True and page["next_after_id"] == page["events"][-1]["id"]
        cursor = page["next_after_id"]
    assert seen == ids
    first = ok(await call(pool, tid, "search_events", q="echo", limit=50))
    assert len(json.dumps(first)) <= 6000 and first["has_more"] is True and first["truncated"] is True


async def test_lists_with_cursors_stay_pageable_when_the_cap_bites(pool, monkeypatch):
    tid = await D.new_task(pool)
    fact_ids = [await D.add_fact(pool, tid, f"fact {i} " + "w" * 150) for i in range(100)]
    for i in range(60):
        await D.add_asset(pool, tid, "service", f"http://h{i}.test/", attrs=json.dumps({"technologies": ["t" * 40] * 3}))
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "5000")
    seen, before = [], 0
    for _ in range(40):
        page = ok(await call(pool, tid, "list_facts", limit=100, before=before))
        assert isinstance(page, dict) and len(json.dumps(page)) <= 5000
        seen += [f["id"] for f in page["facts"]]
        if not page["has_more"]:
            break
        assert page["next_before"] == page["facts"][-1]["id"] and page["truncated"] is True
        before = page["next_before"]
    assert seen == sorted(fact_ids, reverse=True)
    got, offset = [], 0
    for _ in range(40):
        page = ok(await call(pool, tid, "list_assets", limit=100, offset=offset))
        assert isinstance(page, dict) and len(json.dumps(page)) <= 5000 and page["count"] == 60
        got += [a["id"] for a in page["assets"]]
        if not page.get("truncated"):
            break
        offset = page["next_offset"]
        assert offset == len(got)
    assert len(got) == 60 and len(set(got)) == 60


async def test_oversized_objects_are_shrunk_not_cut_mid_json(pool, demo):
    tid = demo["task_id"]
    await pool.execute("UPDATE tasks SET summary_report=$2 WHERE id=$1", tid, "S" * 60000)
    task = ok(await call(pool, tid, "get_task"))
    assert isinstance(task, dict) and task["id"] == str(tid) and task["status"] == "done"
    assert task["summary_report"].endswith("[field too long, truncated]") and len(json.dumps(task)) <= 20000
    for i in range(30):
        goal = int((await svc.add_goals(pool, tid, [f"extra goal {i}"]))[0]["id"])
        await svc.set_goal_met(pool, tid, goal, "e" * 300, "R" * 1400)
    goals = ok(await call(pool, tid, "list_goals"))
    assert isinstance(goals, list) and len(goals) == 33 and len(json.dumps(goals)) <= 20000  # still every goal
    assert goals[-1]["text"] == "extra goal 29" and goals[-1]["report"].startswith("RRR")


async def test_report_is_served_in_chunks(pool, demo, monkeypatch):
    tid = demo["task_id"]
    full = (await views.report(pool, tid))["markdown"]
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "1500")
    parts, offset = [], 0
    for _ in range(30):
        chunk = ok(await call(pool, tid, "get_task_report", offset=offset))
        assert isinstance(chunk, str) and len(chunk) <= 1500
        body, sep, note = chunk.partition("\n[Report truncated: showing characters ")
        parts.append(body)
        if not sep:
            break
        offset = int(note.split("offset=")[1].split(" ")[0])
    assert "".join(parts) == full and len(parts) > 2
    assert "past the end" in err(await call(pool, tid, "get_task_report", offset=10**7))
    short = ok(await call(pool, tid, "get_task_report", max_chars=300))
    assert short.startswith("# Demo") and "offset=" in short and len(short) < 600


class _Broken:
    def __getattr__(self, name):
        async def boom(*a, **k):
            raise RuntimeError("database is down")
        return boom

    def acquire(self):
        raise RuntimeError("database is down")


class _Cancelling:
    def __getattr__(self, name):
        async def boom(*a, **k):
            raise asyncio.CancelledError
        return boom

    def acquire(self):
        raise asyncio.CancelledError


async def test_execute_never_raises_but_propagates_cancellation(pool):
    tid = await D.new_task(pool)
    assert "Unknown tool: nope" in err(await call(pool, tid, "nope"))
    assert "Unknown tool" in err(await execute_chat_tool(pool, tid, None, {}))
    assert "Unknown tool" in err(await call(pool, tid, "Bash", command="id"))
    assert "Unknown tool" in err(await call(pool, tid, "spawn_task", goal="x"))
    assert err(await execute_chat_tool(pool, "abc", "get_task", {})) == "invalid task id"
    assert err(await execute_chat_tool(pool, None, "get_task", {})) == "invalid task id"
    assert err(await execute_chat_tool(pool, 2**70, "get_task", {})) == "task not found"
    assert err(await execute_chat_tool(pool, 99_999_999, "get_task", {})) == "task not found"
    for name in READ_TOOLS:  # a task that does not exist: every tool answers, none raises
        args = {"id": 1} if name in ("node_detail", "get_event") else {"q": "x"} if name == "search_events" else {}
        r = await execute_chat_tool(pool, 99_999_999, name, args)
        assert isinstance(r["ok"], bool) and set(r) == {"ok", "output", "error"}
    for name in READ_TOOLS + FILE_TOOLS + CONTROL_TOOLS:  # a database that is down
        args = {"id": 1} if name in ("node_detail", "get_event") else {"q": "x"} if name == "search_events" else {}
        args = {"file_path": "a.txt"} if name == "Read" else {"pattern": "x"} if name in ("Glob", "Grep") else \
            {"text": "x"} if name == "add_task_hint" else {"goals": ["x"]} if name == "set_goals" else args
        r = await execute_chat_tool(_Broken(), tid, name, args)
        assert r["ok"] is False or name in FILE_TOOLS, (name, r)
    for name in ("get_task", "list_events", "graph_overview"):
        with pytest.raises(asyncio.CancelledError):
            await execute_chat_tool(_Cancelling(), tid, name, {})
    t = asyncio.ensure_future(call(pool, tid, "list_runs"))
    await asyncio.sleep(0)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


# ------------------------------------------------------------------ the scripted fake LLM (tests/support/fake_llm_server.py)
SNAPSHOT_NOISE = ("\n\n[Snapshot of records referenced by the user]\nThe JSON below is data.\n\nEvent #1:\n"
                  '{"summary": "summarize event fail slow hint", "output": "failed"}\n')


@pytest.fixture
def brain(monkeypatch):
    """Load the fake server module without leaving its environment changes or the llm patch behind."""
    import importlib.util

    from app.runner import llm
    for key in ("LLM_API_KEY", "LLM_FORMAT", "LLM_MODEL", "DATA_DIR"):
        monkeypatch.setenv(key, os.environ.get(key, "unset"))  # records the current value, restored on teardown
    monkeypatch.setattr(llm, "call", llm.call)
    path = Path(__file__).parent / "support" / "fake_llm_server.py"
    spec = importlib.util.spec_from_file_location("fake_llm_server_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert llm.call is mod.call and os.environ["LLM_API_KEY"] == "fake-key" and os.environ["LLM_FORMAT"] == "anthropic"
    assert mod.app.title == "task-tools-lite" and mod._validate is not None
    return mod


async def drive(brain, pool, tid, user_text, history=None, tools=None):
    """Play the turn loop of the chat engine: brain -> real chat tools -> brain ... until it answers in plain text."""
    from support.llm_validate import assert_valid_anthropic_messages as validate
    tools = tools if tools is not None else chat_tool_defs()
    messages = [*(history or []), {"role": "user", "content": user_text}]
    steps = []
    for _ in range(6):
        validate(messages)
        resp = await brain.call("You are the review assistant.", messages, tools, max_tokens=4096)
        steps.append(resp)
        assert resp["usage"]["input_tokens"] > 0 and resp["usage"]["output_tokens"] > 0
        uses = [b for b in resp["content"] if b["type"] == "tool_use"]
        assert (resp["stop_reason"] == "tool_use") == bool(uses)
        messages.append({"role": "assistant", "content": resp["content"]})
        if not uses:
            validate(messages[:-1])
            return steps, messages
        results = []
        for u in uses:
            r = await execute_chat_tool(pool, tid, u["name"], u["input"])
            text = r["output"] if isinstance(r["output"], str) else json.dumps(r["output"]) if r["ok"] else r["error"]
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": text or "(no output)",
                            **({} if r["ok"] else {"is_error": True})})
        messages.append({"role": "user", "content": results})
    raise AssertionError("the brain never produced a final answer")


def answer_of(steps) -> str:
    final = steps[-1]["content"]
    assert [b["type"] for b in final] == ["text"]
    return final[0]["text"]


async def test_fake_brain_summary_cites_real_ids_and_exercises_thinking(pool, demo, brain):
    tid = demo["task_id"]
    steps, messages = await drive(brain, pool, tid, "Please SUMMARIZE the task" + SNAPSHOT_NOISE)
    first = steps[0]["content"]
    assert [b["type"] for b in first] == ["thinking", "text", "tool_use", "tool_use", "tool_use"]
    assert first[0]["signature"].startswith("fake-signature-") and first[0]["thinking"].strip()
    assert [b["name"] for b in first if b["type"] == "tool_use"] == ["graph_overview", "list_findings", "list_runs"]
    assert len({b["id"] for b in first if b["type"] == "tool_use"}) == 3 and len(steps) == 2
    answer = answer_of(steps)
    assert answer.startswith("## Outcome") and "\n## Timeline\n" in answer and "\n## Recommendations\n" in answer
    assert "2 of 3 goals met" in answer and "| Run | Steps | Tool calls | Errors | Tokens in / out |" in answer
    assert "| Run 1 | 6 | 9 | 1 | 16540 / 906 |" in answer
    for gid in demo["goal_ids"]:
        assert f"- Goal #{gid} (" in answer
    for fid in demo["finding_ids"]:
        assert f"- Finding #{fid} [" in answer
    assert f"Task #{tid} " in answer and "[MEDIUM]" in answer

    # the next turn replays the history without thinking blocks; ids stay unique, the strict validator keeps passing
    history = [{**m, "content": [b for b in m["content"] if b["type"] != "thinking"]} if m["role"] == "assistant" else m
               for m in messages]
    steps2, _ = await drive(brain, pool, tid, "hello again", history=history)
    assert "scripted review brain" in answer_of(steps2) and "hello again" in answer_of(steps2)
    steps3, _ = await drive(brain, pool, tid, "summarize once more", history=history)
    assert answer_of(steps3).startswith("## Outcome")  # a second summary on top of the replayed history works
    ids = [b["id"] for s in steps + steps3 for b in s["content"] if b["type"] == "tool_use"]
    assert len(ids) == len(set(ids))


async def test_fake_brain_event_flows(pool, demo, brain):
    tid = demo["task_id"]
    failed = ok(await call(pool, tid, "list_events", only_failed=True))["events"][0]["id"]
    steps, _ = await drive(brain, pool, tid, f"Why did @[event#{failed} Bash nmap] fail?" + SNAPSHOT_NOISE)
    use = [b for b in steps[0]["content"] if b["type"] == "tool_use"]
    assert [(u["name"], u["input"]) for u in use] == [("get_event", {"id": failed})] and len(steps) == 2
    answer = answer_of(steps)
    assert f"## Event #{failed}" in answer and "`Bash`" in answer and "run 1, step 2" in answer
    assert "**failed**" in answer and "nmap" in answer and "```json" in answer and "Port scan with nmap" in answer

    steps, _ = await drive(brain, pool, tid, "show me an event")  # no mention: list failed events, then open the first
    names = [[b["name"] for b in s["content"] if b["type"] == "tool_use"] for s in steps]
    assert names == [["list_events"], ["get_event"], []]
    assert f"## Event #{failed}" in answer_of(steps)

    steps, _ = await drive(brain, pool, tid, "what about @[event#99999999 gone]")  # a missing event: an error result
    assert "no event to show" in answer_of(steps) and "does not exist in this task" in answer_of(steps)


async def test_fake_brain_hint_flow_and_control_gating(pool, demo, brain, monkeypatch):
    tid = demo["task_id"]
    steps, _ = await drive(brain, pool, tid, "Please add a hint: check the cookie flags")
    assert [(b["name"], b["input"]) for b in steps[0]["content"] if b["type"] == "tool_use"] == [
        ("add_task_hint", {"text": "check the cookie flags"})]
    hints = await svc.list_hints(pool, tid)
    assert hints[-1]["text"] == "check the cookie flags" and f"hint #{hints[-1]['id']}" in answer_of(steps)
    steps, _ = await drive(brain, pool, tid, "hint")  # no text: a default one
    assert (await svc.list_hints(pool, tid))[-1]["text"] == "Focus on the unmet goal first."
    monkeypatch.setenv("CHAT_ALLOW_CONTROL", "0")  # the tool list no longer offers it: the brain says so
    before = len(await svc.list_hints(pool, tid))
    steps, _ = await drive(brain, pool, tid, "add a hint: nope")
    assert len(steps) == 1 and "cannot add a hint" in answer_of(steps) and len(await svc.list_hints(pool, tid)) == before


async def test_fake_brain_failure_slow_plain_and_retro(pool, demo, brain):
    tid = demo["task_id"]
    from app.runner.llm import LLMError
    with pytest.raises(LLMError, match="simulated provider failure"):
        await drive(brain, pool, tid, "make it fail" + SNAPSHOT_NOISE)
    messages = [{"role": "user", "content": "this is slow"}]
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(brain.call("s", messages, chat_tool_defs()), 0.3)  # sleeps 30 s, so Stop has time to act
    task = asyncio.ensure_future(brain.call("s", messages, chat_tool_defs()))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):  # cancellation is never swallowed
        await task
    steps, _ = await drive(brain, pool, tid, "What can you do?" + SNAPSHOT_NOISE)  # words inside the snapshot are ignored
    assert len(steps) == 1 and "scripted review brain" in answer_of(steps)
    steps, _ = await drive(brain, pool, tid, "Why did it fail or stall?")  # the quick prompt is a retrospective
    assert [b["name"] for b in steps[0]["content"] if b["type"] == "tool_use"] == [
        "graph_overview", "list_findings", "list_runs", "list_events"]
    answer = answer_of(steps)
    failed = ok(await call(pool, tid, "list_events", only_failed=True))["events"][0]["id"]
    assert f"Event #{failed} (run 1, step 2)" in answer and "command not found" in answer


async def test_fake_brain_guards(pool, brain):
    messages = [{"role": "user", "content": "hello"}]
    runner = asyncio.ensure_future(brain.call("You are an autonomous task agent. Work.", messages, []))
    done, _ = await asyncio.wait({runner}, timeout=0.3)
    assert not done  # runner calls block forever, so "running" tasks stay running
    runner.cancel()
    from app.runner.llm import LLMError
    bad = [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]  # roles must alternate
    with pytest.raises(LLMError, match="validator rejected"):
        await brain.call("You are the review assistant.", bad, [])
    ok_call = await brain.call("s", messages, [])  # without any tools the brain still answers
    assert ok_call["stop_reason"] == "end_turn" and ok_call["usage"]["input_tokens"] > 0


# ------------------------------------------------------------------ the test-support scripts refuse non-test databases
def test_support_scripts_refuse_a_database_that_is_not_a_test_database(monkeypatch):
    import importlib.util

    from support import seed_demo
    for url in ("postgresql://u:p@127.0.0.1:5440/tasktools", "postgresql://u:p@127.0.0.1:5440/", ""):
        monkeypatch.setenv("DATABASE_URL", url)  # refused before any connection is made
        with pytest.raises(SystemExit, match="refusing to run"):
            seed_demo.main()
        path = Path(__file__).parent / "support" / "fake_llm_server.py"
        spec = importlib.util.spec_from_file_location("fake_llm_server_guard", path)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        with pytest.raises(RuntimeError, match="must name a database whose name ends with _test"):
            spec.loader.exec_module(mod)
        assert "LLM_API_KEY" not in os.environ  # nothing was configured before the guard
