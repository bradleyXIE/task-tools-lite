"""Turn engine: rows, tokens, system prompt, busy slot, stop, errors, step limit, recovery."""
# ruff: noqa: F401, F811  (pytest fixtures are imported by name and used as arguments)
import asyncio
import json
import sys

import pytest
from support.chat_fixtures import (
    Gate,
    blocked,
    chat_tools,
    fake_llm,
    llm_key,
    make_task,
    pool,
    resp,
    rows_of,
    text,
    thinking,
    use,
)
from support.llm_stub import StubLLMServer

from app.chat import manager, service
from app.runner import llm
from app.tasks import service as svc

CLOSING = [{"type": "text", "text": service.CLOSING_TEXT}]


async def session_for(pool, tid, title=""):
    return int((await service.create_session(pool, tid, title))["id"])


async def run_turn(pool, tid, sid, msg="hi", llm_text=None, mentions=None):
    mid = await manager.start_turn(pool, tid, sid, msg, llm_text or msg, mentions)
    assert await manager.wait_idle(tid), "turn did not finish"
    return mid


def kinds(rows):
    return [r["kind"] for r in rows]


def ok(output):
    return {"ok": True, "output": output, "error": None}


def fail(msg):
    return {"ok": False, "output": None, "error": msg}


# ------------------------------------------------------------------ happy path
async def test_multi_step_turn_rows_order_tokens_and_inflight_messages(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    chat_tools.handlers["get_task"] = lambda a: ok({"id": tid, "name": "chat demo"})
    chat_tools.handlers["list_events"] = lambda a: fail("bad filter")
    fake_llm.steps = [
        resp(thinking("plan it"), text("Looking around.\nSecond line"), use("tu1", "get_task"),
             use("tu2", "list_events", only_failed=True), usage=(100, 20)),
        resp(use("tu3", "get_task"), usage=(150, 10)),
        resp(thinking("wrap up"), text("Final answer.\nMore"), usage=(200, 30)),
    ]
    mid = await run_turn(pool, tid, sid, "What happened?")

    rows = await rows_of(pool, sid)
    assert [(r["kind"], r["step"]) for r in rows] == [
        ("user", None), ("thinking", 1), ("text", 1), ("tool_use", 1), ("tool_use", 1), ("tool_result", 1),
        ("tool_result", 1), ("tool_use", 2), ("tool_result", 2), ("thinking", 3), ("text", 3), ("result", None)]
    assert rows[0]["id"] == mid and {r["turn"] for r in rows} == {1} and {r["task_id"] for r in rows} == {tid}
    assert rows[0]["detail"] == "What happened?" and rows[0]["metadata"] is None
    assert rows[1]["detail"] == "plan it"
    assert (rows[2]["summary"], rows[2]["detail"]) == ("Looking around.", "Looking around.\nSecond line")
    tu1, tu2, res1, res2 = rows[3], rows[4], rows[5], rows[6]
    assert (tu1["tool_name"], tu1["tool_use_id"], tu1["summary"], json.loads(tu1["detail"])) == ("get_task", "tu1", "get_task {}", {})
    assert tu2["summary"] == 'list_events {"only_failed":true}' and json.loads(tu2["detail"]) == {"only_failed": True}
    assert (res1["tool_use_id"], res1["is_error"], json.loads(res1["detail"])) == ("tu1", False, {"id": tid, "name": "chat demo"})
    assert (res2["tool_use_id"], res2["is_error"], res2["detail"], res2["summary"]) == ("tu2", True, "bad filter", "bad filter")
    last = rows[-1]
    assert (last["summary"], last["is_error"], last["detail"]) == ("completed", False, "")
    assert (last["input_tokens"], last["output_tokens"]) == (450, 60)
    assert all(r["input_tokens"] == 0 for r in rows[:-1])  # tokens live on the result row only

    calls = fake_llm.calls
    assert len(calls) == 3 and all(c["kw"] == {"max_tokens": 4096} for c in calls)
    assert [t["name"] for t in calls[0]["tools"]] == ["get_task", "list_events", "slow"]
    assert calls[0]["messages"] == [{"role": "user", "content": "What happened?"}]
    # the in-flight assistant message keeps the raw blocks, thinking (with its signature) included
    assistant = calls[1]["messages"][1]["content"]
    assert assistant[0] == thinking("plan it") and [b["type"] for b in assistant] == ["thinking", "text", "tool_use", "tool_use"]
    assert calls[1]["messages"][2]["content"][1] == {"type": "tool_result", "tool_use_id": "tu2", "content": "bad filter",
                                                      "is_error": True}
    assert len(calls[2]["messages"]) == 5
    assert chat_tools.calls[0][:2] == (tid, "get_task") and chat_tools.calls[1][2] == {"only_failed": True}

    listing = await service.list_sessions(pool, tid)
    assert listing["totals"] == {"input_tokens": 450, "output_tokens": 60}
    assert (listing["sessions"][0]["turns"], listing["sessions"][0]["messages"]) == (1, 12)

    # the next turn rebuilds the history from rows: no thinking, tool pairs intact
    fake_llm.steps = [resp(text("Sure."), usage=(5, 1))]
    await run_turn(pool, tid, sid, "And now?")
    msgs = fake_llm.calls[-1]["messages"]
    assert "thinking" not in json.dumps(msgs)
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant", "user", "assistant", "user"]
    assert msgs[1]["content"][0] == {"type": "text", "text": "Looking around.\nSecond line"}
    assert msgs[-1] == {"role": "user", "content": "And now?"}
    totals = (await service.list_sessions(pool, tid))["totals"]
    assert totals == {"input_tokens": 455, "output_tokens": 61}


async def test_system_prompt_is_constant_within_a_turn(pool, fake_llm, chat_tools):
    tid = await make_task(pool, "original name")
    sid = await session_for(pool, tid)

    async def mutate(args):  # changes the task under the agent's feet
        await svc.add_goals(pool, tid, ["a new goal"])
        await pool.execute("UPDATE tasks SET name = 'renamed' WHERE id = $1", tid)
        return ok("changed")
    chat_tools.handlers["get_task"] = mutate
    fake_llm.steps = [resp(use("a", "get_task")), resp(use("b", "get_task")), resp(text("done"))]
    await run_turn(pool, tid, sid)
    systems = [c["system"] for c in fake_llm.calls]
    assert len(systems) == 3 and len(set(systems)) == 1
    assert "Goals met: 0 of 0" in systems[0] and "original name" in systems[0] and f"Task #{tid}" in systems[0]
    assert "get_task, list_events, slow" in systems[0]  # the tools actually offered
    # a later turn takes a fresh snapshot
    fake_llm.steps = [resp(text("ok"))]
    await run_turn(pool, tid, sid, "again")
    assert "Goals met: 0 of 2" in fake_llm.calls[-1]["system"] and "renamed" in fake_llm.calls[-1]["system"]


async def test_mentions_llm_text_goes_to_the_model_and_metadata(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    mentions = [{"kind": "goal", "id": "1", "label": "g"}]
    fake_llm.steps = [resp(text("a1")), resp(text("a2")), resp(text("a3"))]
    await run_turn(pool, tid, sid, "look at @[goal#1 g]", "look at @[goal#1 g]\n\n[Snapshot]\n{...}", mentions)
    assert fake_llm.calls[0]["messages"] == [{"role": "user", "content": "look at @[goal#1 g]\n\n[Snapshot]\n{...}"}]
    user_row = (await rows_of(pool, sid))[0]
    assert user_row["detail"] == "look at @[goal#1 g]"  # the UI shows what the user typed
    assert json.loads(user_row["metadata"]) == {"llm_text": "look at @[goal#1 g]\n\n[Snapshot]\n{...}", "mentions": mentions}
    await run_turn(pool, tid, sid, "second")  # previous turn still uses its expanded text
    assert fake_llm.calls[1]["messages"][0]["content"].endswith("{...}")
    await run_turn(pool, tid, sid, "third")  # now it is two turns old: raw text
    assert fake_llm.calls[2]["messages"][0]["content"] == "look at @[goal#1 g]"


# ------------------------------------------------------------------ busy slot
async def test_slot_is_exclusive_per_task_and_released(pool, fake_llm, chat_tools):
    t1, t2 = await make_task(pool), await make_task(pool)
    s1, s2 = await session_for(pool, t1), await session_for(pool, t2)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("first done"))), resp(text("other task done"))]
    won = await asyncio.gather(manager.start_turn(pool, t1, s1, "a", "a"), manager.start_turn(pool, t1, s1, "b", "b"),
                               return_exceptions=True)
    assert sorted(type(r).__name__ for r in won) == ["Busy", "int"]  # exactly one winner
    assert manager.is_busy(t1) and manager.running_session(t1) == s1 and not manager.is_busy(t2)
    st = manager.status(t1)
    assert st["running"] is True and st["session_id"] == str(s1) and isinstance(st["started_at"], str)
    assert await pool.fetchval("SELECT count(*) FROM chat_messages WHERE session_id=$1 AND kind='user'", s1) == 1
    await gate.reached.wait()
    # another task is independent
    await run_turn(pool, t2, s2, "other")
    assert [r["kind"] for r in await rows_of(pool, s2)] == ["user", "text", "result"]
    gate.release.set()
    assert await manager.wait_idle(t1)
    assert not manager.is_busy(t1) and manager.status(t1)["running"] is False
    assert kinds(await rows_of(pool, s1)) == ["user", "text", "result"]


# ------------------------------------------------------------------ failures
async def test_llm_error_writes_error_and_result_without_secrets(pool, fake_llm, chat_tools, llm_key):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    body = f"LLM HTTP 401: x-api-key: {llm_key} authorization: Bearer {llm_key} " + "e" * 900
    fake_llm.steps = [llm.LLMError(body)]
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "error", "result"]
    err, res = rows[1], rows[2]
    assert err["is_error"] and err["step"] == 1 and len(err["detail"]) <= 500 and err["detail"].startswith("LLM HTTP 401")
    assert (res["summary"], res["is_error"]) == ("error", True)
    assert llm_key not in json.dumps([{k: str(v) for k, v in dict(r).items()} for r in rows])
    assert not manager.is_busy(tid)
    # the broken turn is repaired in the next request; the chat keeps working
    fake_llm.steps = [resp(text("fine"))]
    await run_turn(pool, tid, sid, "retry")
    assert fake_llm.calls[-1]["messages"][:2] == [{"role": "user", "content": "hi"}, {"role": "assistant", "content": CLOSING}]


async def test_unexpected_exception_is_contained(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    fake_llm.steps = [RuntimeError("boom")]
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "error", "result"]
    assert rows[1]["detail"] == "RuntimeError: boom" and rows[2]["summary"] == "error"
    assert not manager.is_busy(tid)


async def test_step_limit_ends_with_max_steps(pool, fake_llm, chat_tools, monkeypatch):
    monkeypatch.setenv("CHAT_MAX_STEPS", "3")
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    fake_llm.steps = [resp(use(f"s{i}", "get_task"), usage=(10, 1)) for i in (1, 2, 3)]
    await run_turn(pool, tid, sid)
    assert len(fake_llm.calls) == 3
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "tool_use", "tool_result"] * 1 + ["tool_use", "tool_result"] * 2 + ["text", "result"]
    limit, res = rows[-2], rows[-1]
    assert (limit["detail"], limit["step"]) == (manager.STEP_LIMIT_TEXT, 4)
    assert (res["summary"], res["is_error"], res["input_tokens"], res["output_tokens"]) == ("max_steps", True, 30, 3)
    fake_llm.steps = [resp(text("continuing"))]
    await run_turn(pool, tid, sid, "continue")
    msgs = fake_llm.calls[-1]["messages"]
    assert msgs[-2] == {"role": "assistant", "content": [{"type": "text", "text": manager.STEP_LIMIT_TEXT}]}


async def test_empty_response_and_token_limit_note(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    fake_llm.steps = [resp(thinking("hmm"), stop="max_tokens")]
    await run_turn(pool, tid, sid, "q1")
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "thinking", "error", "result"]
    assert rows[2]["detail"] == "The model returned an empty response (stop reason: max_tokens)"
    fake_llm.steps = [resp(text("partial answer"), stop="max_tokens")]
    await run_turn(pool, tid, sid, "q2")
    last = (await rows_of(pool, sid))[-1]
    assert last["summary"] == "completed" and not last["is_error"] and "cut off" in last["detail"]


async def test_missing_toolset_is_a_clean_error(pool, fake_llm, monkeypatch):
    monkeypatch.setitem(sys.modules, "app.chat.tools", None)  # as if Backend-B's module did not exist
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "error", "result"] and "toolset is not installed" in rows[1]["detail"]
    assert not fake_llm.calls and not manager.is_busy(tid)


# ------------------------------------------------------------------ tools
async def test_tool_ids_missing_or_repeated_are_made_unique(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    fake_llm.steps = [
        resp(use(None, "get_task"), use("dup", "get_task")),   # first has no id at all
        resp(use("dup", "list_events")),                       # same id again in the next step
        resp(use("", "get_task")),                             # empty id
        resp(text("done")),
    ]
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    ids = [r["tool_use_id"] for r in rows if r["kind"] == "tool_use"]
    assert len(ids) == 4 and len(set(ids)) == 4 and all(ids) and ids[1] == "dup"
    assert [r["tool_use_id"] for r in rows if r["kind"] == "tool_result"] == ids
    assert [r["tool_name"] for r in rows if r["kind"] == "tool_use"] == ["get_task", "get_task", "list_events", "get_task"]
    # a later turn that reuses an id is fine too
    fake_llm.steps = [resp(use("dup", "get_task")), resp(text("ok"))]
    await run_turn(pool, tid, sid, "again")
    all_ids = [r["tool_use_id"] for r in await pool.fetch(
        "SELECT tool_use_id FROM chat_messages WHERE session_id=$1 AND kind='tool_use'", sid)]
    assert len(set(all_ids)) == len(all_ids) == 5


async def test_tool_exception_is_an_error_result_not_a_dead_turn(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)

    def boom(args):
        raise RuntimeError("tool bug")
    chat_tools.handlers["get_task"] = boom
    fake_llm.steps = [resp(use("a", "get_task")), resp(text("recovered"))]
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    res = next(r for r in rows if r["kind"] == "tool_result")
    assert res["is_error"] and res["detail"] == "Tool failed: RuntimeError: tool bug"
    assert rows[-1]["summary"] == "completed"
    assert fake_llm.calls[1]["messages"][-1]["content"][0]["is_error"] is True


async def test_tool_output_is_capped_and_empty_output_is_labelled(pool, fake_llm, chat_tools, monkeypatch):
    monkeypatch.setenv("TOOL_OUTPUT_CAP", "100")
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    chat_tools.handlers["get_task"] = lambda a: ok("x" * 500)
    chat_tools.handlers["list_events"] = lambda a: ok({"items": ["y" * 80] * 5})
    chat_tools.handlers["slow"] = lambda a: ok(None)
    fake_llm.steps = [resp(use("a", "get_task"), use("b", "list_events"), use("c", "slow")), resp(text("done"))]
    await run_turn(pool, tid, sid)
    results = [r for r in await rows_of(pool, sid) if r["kind"] == "tool_result"]
    assert [len(r["detail"]) for r in results[:2]] == [100, 100] and results[0]["detail"].endswith("[output truncated]")
    assert results[1]["detail"].startswith('{"items": ["yyy') and results[2]["detail"] == ""
    sent = fake_llm.calls[1]["messages"][-1]["content"]
    assert [b["content"] for b in sent[:2]] == [results[0]["detail"], results[1]["detail"]]
    assert sent[2]["content"] == "(no output)"


# ------------------------------------------------------------------ stop and shutdown
async def test_stop_during_llm_call_writes_stopped_and_next_turn_works(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("never seen"), usage=(9, 9)))]
    await manager.start_turn(pool, tid, sid, "long question", "long question")
    await gate.reached.wait()
    assert manager.stop(tid) == "stopping"
    assert await manager.wait_idle(tid)
    assert manager.stop(tid) == "idle" and not manager.is_busy(tid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "result"]
    assert (rows[1]["summary"], rows[1]["is_error"]) == ("stopped", False)

    fake_llm.steps = [resp(text("fine now"))]
    await run_turn(pool, tid, sid, "second try")
    assert fake_llm.calls[-1]["messages"] == [
        {"role": "user", "content": "long question"},
        {"role": "assistant", "content": CLOSING},
        {"role": "user", "content": "second try"}]
    assert kinds(await rows_of(pool, sid))[-3:] == ["user", "text", "result"]


async def test_stop_during_tools_closes_pending_tool_uses(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    gate = Gate.new()

    async def slow(args):
        await gate.hold()
        return ok("never")
    chat_tools.handlers["slow"] = slow
    fake_llm.steps = [resp(text("go"), use("a", "get_task"), use("b", "slow"), use("c", "get_task"), usage=(10, 5))]
    await manager.start_turn(pool, tid, sid, "q", "q")
    await gate.reached.wait()
    assert manager.stop(tid) == "stopping"
    assert await manager.wait_idle(tid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "text", "tool_use", "tool_use", "tool_use", "tool_result", "tool_result",
                           "tool_result", "result"]
    done, pending_b, pending_c, res = rows[5], rows[6], rows[7], rows[8]
    assert (done["tool_use_id"], done["is_error"]) == ("a", False)
    assert [(r["tool_use_id"], r["is_error"], r["detail"]) for r in (pending_b, pending_c)] == [
        ("b", True, "Interrupted"), ("c", True, "Interrupted")]
    assert (res["summary"], res["input_tokens"], res["output_tokens"]) == ("stopped", 10, 5)
    assert [name for _, name, _ in chat_tools.calls] == ["get_task", "slow"]  # c never started
    fake_llm.steps = [resp(text("ok"))]
    await run_turn(pool, tid, sid, "next")  # history (validated by the fake) pairs every tool_use
    msgs = fake_llm.calls[-1]["messages"]
    assert [b["tool_use_id"] for b in msgs[2]["content"]] == ["a", "b", "c"] and msgs[3]["content"] == CLOSING


async def test_stop_before_the_first_step_still_settles(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    await manager.start_turn(pool, tid, sid, "q", "q")
    assert manager.stop(tid) == "stopping"  # the runner has not started yet
    assert await manager.wait_idle(tid)
    assert kinds(await rows_of(pool, sid)) == ["user", "result"]
    assert (await rows_of(pool, sid))[1]["summary"] == "stopped" and not fake_llm.calls


async def test_shutdown_cancels_and_settles_running_turns(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("never")))]
    await manager.start_turn(pool, tid, sid, "q", "q")
    await gate.reached.wait()
    await manager.shutdown()
    assert not manager.is_busy(tid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "result"] and rows[1]["summary"] == "stopped" and rows[1]["detail"] == "Server shutting down"
    await manager.shutdown()  # nothing running: a no-op


# ------------------------------------------------------------------ recovery
async def test_recover_interrupted_is_idempotent(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    s1, s2, s3, live = [await session_for(pool, tid) for _ in range(4)]
    await service.add_user_message(pool, tid, s1, "q", "q")                       # crashed mid tool call
    await service.add_message(pool, s1, tid, 1, "text", step=1, detail="checking")
    await service.add_message(pool, s1, tid, 1, "tool_use", step=1, tool_name="get_task", tool_use_id="dangling",
                              detail="{}")
    await service.add_user_message(pool, tid, s2, "done q", "done q")              # settled: untouched
    await service.add_message(pool, s2, tid, 1, "result", summary="completed")
    await service.add_user_message(pool, tid, s3, "never started", "never started")
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("late")))]
    await manager.start_turn(pool, tid, live, "running now", "running now")       # a live turn is never touched
    await gate.reached.wait()

    assert await manager.recover_interrupted(pool, task_ids=[tid]) == 2  # s1 and s3; s2 is settled, live is running
    r1, r2, r3, rl = [await rows_of(pool, s) for s in (s1, s2, s3, live)]
    assert kinds(r1) == ["user", "text", "tool_use", "tool_result", "result"]
    assert (r1[3]["tool_use_id"], r1[3]["is_error"], r1[3]["detail"]) == ("dangling", True, "Interrupted")
    assert (r1[4]["summary"], r1[4]["is_error"], r1[4]["detail"]) == ("interrupted", True, "Turn interrupted by a server restart")
    assert kinds(r2) == ["user", "result"] and r2[1]["summary"] == "completed"
    assert kinds(r3) == ["user", "result"] and r3[1]["summary"] == "interrupted"
    assert kinds(rl) == ["user"]

    counts = [len(await rows_of(pool, s)) for s in (s1, s2, s3, live)]
    assert await manager.recover_interrupted(pool, task_ids=[tid]) == 0
    assert [len(await rows_of(pool, s)) for s in (s1, s2, s3, live)] == counts  # idempotent
    gate.release.set()
    assert await manager.wait_idle(tid)
    assert kinds(await rows_of(pool, live)) == ["user", "text", "result"]

    # a recovered session is usable: its history is repaired on the next message
    fake_llm.steps = [resp(text("back"))]
    await run_turn(pool, tid, s1, "are you there?")
    msgs = fake_llm.calls[-1]["messages"]
    assert msgs[2]["content"][0]["content"] == "Interrupted" and msgs[3]["content"] == CLOSING


# ------------------------------------------------------------------ the real llm adapter over HTTP
@pytest.fixture
def stub_server():
    started: list[StubLLMServer] = []

    def make(fmt, key, script):
        s = StubLLMServer(fmt, key, script)
        s.start()
        started.append(s)
        return s
    yield make
    for s in started:
        s.stop()


def point_llm_at(monkeypatch, server, fmt):
    monkeypatch.setenv("LLM_API_KEY", server.key)
    monkeypatch.setenv("LLM_FORMAT", fmt)
    monkeypatch.setenv("LLM_MODEL", "stub-model")
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.port}" + ("/v1" if fmt == "openai" else ""))


@pytest.mark.parametrize("fmt", ["anthropic", "openai"])
async def test_real_adapter_wire_format_for_both_providers(pool, chat_tools, stub_server, monkeypatch, fmt):
    key = "stub-key-for-http-test-123"
    server = stub_server(fmt, key, [("tool", "Checking.", "get_task", {}), ("text", "All good."), ("text", "Second answer.")])
    point_llm_at(monkeypatch, server, fmt)
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    chat_tools.handlers["get_task"] = lambda a: ok({"id": tid})
    await run_turn(pool, tid, sid, "How did it go?")
    await run_turn(pool, tid, sid, "And the second question?")  # replays turn 1 (tool pair included) to the provider
    assert server.errors == [], server.errors
    assert len(server.requests) == 3
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "text", "tool_use", "tool_result", "text", "result", "user", "text", "result"]
    assert [(r["input_tokens"], r["output_tokens"]) for r in rows if r["kind"] == "result"] == [(22, 6), (11, 3)]
    assert rows[1]["detail"] == "Checking." and rows[4]["detail"] == "All good." and rows[7]["detail"] == "Second answer."
    assert json.loads(rows[3]["detail"]) == {"id": tid}
    assert server.requests[0]["max_tokens"] == 4096
    # the credential travels only in a header: it is nowhere in the rows
    assert key not in json.dumps([{k: str(v) for k, v in dict(r).items()} for r in rows])


async def test_real_adapter_http_error_never_leaks_the_key(pool, chat_tools, stub_server, monkeypatch):
    key = "stub-key-for-http-test-123"
    body = json.dumps({"error": {"message": f"invalid x-api-key: {key}", "detail": "d" * 900}})
    server = stub_server("anthropic", key, [("http_error", 401, body)])
    point_llm_at(monkeypatch, server, "anthropic")
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    assert kinds(rows) == ["user", "error", "result"]
    assert rows[1]["detail"].startswith("LLM HTTP 401") and len(rows[1]["detail"]) <= 500
    assert key not in json.dumps([{k: str(v) for k, v in dict(r).items()} for r in rows])
    assert rows[2]["summary"] == "error" and not manager.is_busy(tid)


async def test_duplicate_ids_inside_one_response_are_made_unique(pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    fake_llm.steps = [resp(use("x", "get_task"), use("x", "list_events"), use("x", "get_task")), resp(text("done"))]
    await run_turn(pool, tid, sid)
    rows = await rows_of(pool, sid)
    ids = [r["tool_use_id"] for r in rows if r["kind"] == "tool_use"]
    assert ids[0] == "x" and len(set(ids)) == 3
    assert [r["tool_use_id"] for r in rows if r["kind"] == "tool_result"] == ids


async def test_long_tool_loop_shrinks_older_results_to_fit_the_context(pool, fake_llm, chat_tools, monkeypatch):
    monkeypatch.setenv("CHAT_CONTEXT_CHARS", "3000")
    tid = await make_task(pool)
    sid = await session_for(pool, tid)
    chat_tools.handlers["get_task"] = lambda a: ok("r" * 2000)
    fake_llm.steps = [resp(use("a", "get_task")), resp(use("b", "get_task")), resp(use("c", "get_task")), resp(text("done"))]
    await run_turn(pool, tid, sid)

    def results(call):
        return [b["content"] for m in call["messages"] if isinstance(m["content"], list)
                for b in m["content"] if b["type"] == "tool_result"]
    assert [len(c) for c in results(fake_llm.calls[1])] == [2000]              # still within the budget
    third = results(fake_llm.calls[2])
    assert third[0] == "r" * service.OLD_RESULT_CAP + "\n" + service.TRUNC_MARK and third[1] == "r" * 2000
    last = results(fake_llm.calls[3])
    assert [c.endswith(service.TRUNC_MARK) for c in last] == [True, True, False]
    rows = [r for r in await rows_of(pool, sid) if r["kind"] == "tool_result"]
    assert [len(r["detail"]) for r in rows] == [2000, 2000, 2000]               # stored rows keep the full output
