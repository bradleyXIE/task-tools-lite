"""Chat HTTP API: sessions, messages, send/stop/status, error codes, mentions, lifespan wiring."""
# ruff: noqa: F401, F811  (pytest fixtures are imported by name and used as arguments)
import asyncio
import sys

from support.chat_fixtures import (
    Gate,
    blocked,
    chat_tools,
    client,
    fake_llm,
    llm_key,
    make_task,
    mentions_stub,
    pool,
    resp,
    rows_of,
    text,
    thinking,
    use,
)

from app.chat import manager, service
from app.tasks import service as svc

BUSY = "The review agent is still working on the previous message"


def url(tid, path=""):
    return f"/api/tasks/{tid}/chat{path}"


async def send(client, tid, message="hi", **extra):
    return await client.post(url(tid), json={"message": message, **extra})


async def idle(tid):
    assert await manager.wait_idle(tid), "turn did not finish"


async def msgs(client, tid, sid, query=""):
    r = await client.get(url(tid, f"/sessions/{sid}/messages{query}"))
    assert r.status_code == 200, r.text
    return r.json()


def ok(output):
    return {"ok": True, "output": output, "error": None}


# ------------------------------------------------------------------ 404s
async def test_unknown_and_deleted_tasks_are_404_everywhere(client, pool, fake_llm, chat_tools):
    live = await make_task(pool)
    sid = (await client.post(url(live, "/sessions"))).json()["id"]
    gone = await make_task(pool)
    gone_sid = (await client.post(url(gone, "/sessions"))).json()["id"]
    await svc.delete_task(pool, gone)  # soft delete
    for tid, session in ((987654321, 1), (gone, gone_sid)):
        calls = [
            client.get(url(tid, "/sessions")), client.post(url(tid, "/sessions")),
            client.patch(url(tid, f"/sessions/{session}"), json={"title": "x"}),
            client.delete(url(tid, f"/sessions/{session}")),
            client.get(url(tid, f"/sessions/{session}/messages")),
            client.get(url(tid, f"/sessions/{session}/messages/1")),
            client.post(url(tid), json={"message": "hello"}),
            client.get(url(tid, "/status")), client.post(url(tid, "/stop")),
        ]
        for r in await asyncio.gather(*calls):
            assert r.status_code == 404, (tid, r.request.method, r.request.url, r.text)
    assert (await client.get(url(live, "/status"))).status_code == 200  # the live task is unaffected
    assert (await client.get(url(live, f"/sessions/{sid}/messages"))).status_code == 200


async def test_session_of_another_task_and_message_of_another_session_are_404(client, pool, fake_llm, chat_tools):
    t1, t2 = await make_task(pool), await make_task(pool)
    s1 = (await client.post(url(t1, "/sessions"))).json()["id"]
    s1b = (await client.post(url(t1, "/sessions"))).json()["id"]
    fake_llm.steps = [resp(text("answer"))]
    assert (await send(client, t1, "question", session_id=s1)).status_code == 202
    await idle(t1)
    mid = (await msgs(client, t1, s1))["messages"][0]["id"]
    for r in await asyncio.gather(
        client.get(url(t2, f"/sessions/{s1}/messages")), client.get(url(t2, f"/sessions/{s1}/messages/{mid}")),
        client.patch(url(t2, f"/sessions/{s1}"), json={"title": "x"}), client.delete(url(t2, f"/sessions/{s1}")),
        send(client, t2, "hello", session_id=s1),
        client.get(url(t1, f"/sessions/{s1b}/messages/{mid}")),  # right task, wrong session
        client.get(url(t1, f"/sessions/{s1}/messages/987654321")),
    ):
        assert r.status_code == 404, (r.request.url, r.text)
    assert (await client.get(url(t1, f"/sessions/{s1}/messages/{mid}"))).status_code == 200
    # nothing leaked into the other task
    assert (await client.get(url(t2, "/sessions"))).json()["sessions"] == []


# ------------------------------------------------------------------ sessions
async def test_session_endpoints(client, pool):
    tid = await make_task(pool)
    assert (await client.get(url(tid, "/sessions"))).json() == {
        "sessions": [], "current": None, "totals": {"input_tokens": 0, "output_tokens": 0}}
    r = await client.post(url(tid, "/sessions"))  # no body
    assert r.status_code == 201
    a = r.json()
    assert set(a) == {"id", "task_id", "seq", "title", "created_at", "updated_at", "messages", "turns", "input_tokens",
                      "output_tokens", "running"}
    assert (a["seq"], a["title"], a["task_id"], a["running"]) == (1, "", str(tid), False) and isinstance(a["id"], str)
    b = (await client.post(url(tid, "/sessions"), json={"title": "  Retro  "})).json()
    assert (b["seq"], b["title"]) == (2, "Retro")
    assert (await client.post(url(tid, "/sessions"), json={"title": "t" * 121})).status_code == 400
    listing = (await client.get(url(tid, "/sessions"))).json()
    assert [s["id"] for s in listing["sessions"]] == [b["id"], a["id"]] and listing["current"] == b["id"]

    r = await client.patch(url(tid, f"/sessions/{a['id']}"), json={"title": " Renamed "})
    assert r.status_code == 200 and r.json()["title"] == "Renamed" and r.json()["id"] == a["id"]
    for bad in ({"title": ""}, {"title": "   "}, {"title": "t" * 121}, {}):
        assert (await client.patch(url(tid, f"/sessions/{a['id']}"), json=bad)).status_code == 400
    assert (await client.patch(url(tid, f"/sessions/{a['id']}"), json={"title": "t" * 120})).status_code == 200

    assert (await client.delete(url(tid, f"/sessions/{b['id']}"))).json() == {"ok": True}
    assert (await client.delete(url(tid, f"/sessions/{b['id']}"))).status_code == 404
    listing = (await client.get(url(tid, "/sessions"))).json()
    assert [s["id"] for s in listing["sessions"]] == [a["id"]] and listing["current"] == a["id"]
    c = (await client.post(url(tid, "/sessions"))).json()
    assert c["seq"] == 2  # MAX(seq)+1: the number of the deleted newest session is free again


async def test_out_of_range_ids_and_limits_never_produce_a_500(client, pool, fake_llm):
    tid = await make_task(pool)
    sid = (await client.post(url(tid, "/sessions"))).json()["id"]
    big = "9" * 25
    for path in (f"/api/tasks/{big}/chat/sessions", f"/api/tasks/{big}/chat/status", "/api/tasks/-1/chat/sessions"):
        r = await client.get(path)
        assert (r.status_code, r.json()) == (404, {"detail": "task not found"})
    for path in (f"/sessions/{big}/messages", f"/sessions/{sid}/messages/{big}", "/sessions/0/messages"):
        assert (await client.get(url(tid, path))).status_code == 404
    assert (await client.delete(url(tid, f"/sessions/{big}"))).status_code == 404
    assert (await send(client, tid, "x", session_id=big)).status_code == 404
    assert (await send(client, tid, "x", session_id=-3)).status_code == 404
    for query in ("?limit=-5", "?limit=0", "?limit=99999", "?after_id=-1", "?before_id=-1", f"?after_id={big}",
                  f"?before_id={big}"):
        r = await client.get(url(tid, f"/sessions/{sid}/messages{query}"))
        assert r.status_code == 200 and r.json()["messages"] == [], query
    for query in ("?after_id=abc", "?before_id=1.5", "?limit=x"):
        assert (await client.get(url(tid, f"/sessions/{sid}/messages{query}"))).status_code == 422


# ------------------------------------------------------------------ send, rows, pagination
async def test_send_creates_session_persists_rows_and_paginates(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    chat_tools.handlers["get_task"] = lambda a: ok("X" * 9500)  # longer than the 8000 char list cut
    fake_llm.steps = [
        resp(thinking("t" * 9000), text("Let me look.\nOne moment"), use("a", "get_task"), usage=(120, 12)),
        resp(text("The task is fine."), usage=(150, 8)),
    ]
    r = await send(client, tid, "How did it go?\nPlease be brief")
    assert r.status_code == 202
    body = r.json()
    assert set(body) == {"status", "session_id", "message_id"} and body["status"] == "accepted"
    sid, mid = body["session_id"], body["message_id"]
    assert isinstance(sid, str) and isinstance(mid, str)
    first = await msgs(client, tid, sid)  # the user row exists as soon as the request returned
    assert first["messages"][0]["id"] == mid and first["messages"][0]["kind"] == "user"
    await idle(tid)

    page = await msgs(client, tid, sid)
    rows = page["messages"]
    assert [m["kind"] for m in rows] == ["user", "thinking", "text", "tool_use", "tool_result", "text", "result"]
    assert page["has_more"] is False and page["last_id"] == rows[-1]["id"]
    assert [int(m["id"]) for m in rows] == sorted(int(m["id"]) for m in rows)
    assert set(rows[0]) == {"id", "session_id", "turn", "step", "kind", "tool_name", "tool_use_id", "is_error", "summary",
                            "detail", "detail_truncated", "metadata", "input_tokens", "output_tokens", "created_at"}
    assert rows[0]["detail"] == "How did it go?\nPlease be brief" and rows[0]["summary"] == "How did it go?"
    thinking_row, tool_result = rows[1], rows[4]
    assert thinking_row["detail_truncated"] is True and len(thinking_row["detail"]) == 8000
    assert tool_result["detail_truncated"] is True and len(tool_result["detail"]) == 8000
    assert tool_result["tool_name"] == "get_task" and tool_result["tool_use_id"] == "a"
    full = (await client.get(url(tid, f"/sessions/{sid}/messages/{tool_result['id']}"))).json()
    assert full["detail"] == "X" * 9500 and full["detail_truncated"] is False
    assert rows[-1]["summary"] == "completed" and (rows[-1]["input_tokens"], rows[-1]["output_tokens"]) == (270, 20)

    sess = (await client.get(url(tid, "/sessions"))).json()
    s = sess["sessions"][0]
    assert (s["id"], s["seq"], s["title"], s["turns"], s["messages"]) == (sid, 1, "How did it go?", 1, 7)
    assert (s["input_tokens"], s["output_tokens"], s["running"]) == (270, 20, False)
    assert sess["totals"] == {"input_tokens": 270, "output_tokens": 20} and sess["current"] == sid

    # pagination: latest N, older pages, forward pages
    ids = [m["id"] for m in rows]
    latest = await msgs(client, tid, sid, "?limit=3")
    assert [m["id"] for m in latest["messages"]] == ids[-3:] and latest["has_more"] is True
    older = await msgs(client, tid, sid, f"?before_id={latest['messages'][0]['id']}&limit=2")
    assert [m["id"] for m in older["messages"]] == ids[-5:-3] and older["has_more"] is True
    oldest = await msgs(client, tid, sid, f"?before_id={ids[2]}&limit=50")
    assert [m["id"] for m in oldest["messages"]] == ids[:2] and oldest["has_more"] is False
    collected, after = [], "0"
    for _ in range(10):
        pg = await msgs(client, tid, sid, f"?after_id={after}&limit=3")
        collected += [m["id"] for m in pg["messages"]]
        after = pg["last_id"]
        if not pg["has_more"]:
            break
    assert collected == ids and after == ids[-1]
    assert await msgs(client, tid, sid, f"?after_id={ids[-1]}") == {"messages": [], "has_more": False, "last_id": ids[-1]}
    assert (await client.get(url(tid, f"/sessions/{sid}/messages?after_id=1&before_id=2"))).status_code == 400


async def test_title_rule_and_session_choice(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    fake_llm.steps = [resp(text("a1")), resp(text("a2")), resp(text("a3")), resp(text("a4"))]
    long_msg = "Why did the scan of the staging cluster stop so early and what should we change?"
    r1 = await send(client, tid, long_msg)
    s1 = r1.json()["session_id"]
    await idle(tid)
    title = (await client.get(url(tid, "/sessions"))).json()["sessions"][0]["title"]
    assert title == long_msg[:37] + "..." and len(title) == 40
    r2 = await send(client, tid, "Second message")  # same (current) session, title stays
    assert r2.json()["session_id"] == s1
    await idle(tid)
    assert (await client.get(url(tid, "/sessions"))).json()["sessions"][0]["title"] == title

    s2 = (await client.post(url(tid, "/sessions"))).json()["id"]  # new session becomes current
    r3 = await send(client, tid, "Hello there")
    assert r3.json()["session_id"] == s2
    await idle(tid)
    r4 = await send(client, tid, "Back in the first one", session_id=int(s1))  # explicit id, int or string
    assert r4.json()["session_id"] == s1
    await idle(tid)
    by_id = {s["id"]: s for s in (await client.get(url(tid, "/sessions"))).json()["sessions"]}
    assert by_id[s2]["title"] == "Hello there" and by_id[s1]["turns"] == 3 and by_id[s2]["turns"] == 1
    # each session keeps its own LLM context
    assert fake_llm.calls[3]["messages"][-1] == {"role": "user", "content": "Back in the first one"}
    assert len(fake_llm.calls[2]["messages"]) == 1  # the new session started with a clean context


async def test_send_validation(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    for bad in ("", "   ", "\n\t \n"):
        r = await send(client, tid, bad)
        assert r.status_code == 400 and "detail" in r.json()
    assert (await client.post(url(tid), json={})).status_code == 400
    r = await send(client, tid, "x" * 20001)
    assert r.status_code == 400 and "20000" in r.json()["detail"]
    assert (await send(client, tid, "hi", session_id="abc")).status_code == 400
    assert (await client.get(url(tid, "/sessions"))).json()["sessions"] == []  # rejected requests left nothing behind
    fake_llm.steps = [resp(text("long but fine"))]
    assert (await send(client, tid, "x" * 20000)).status_code == 202
    await idle(tid)


async def test_503_when_llm_is_not_configured(client, pool, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    tid = await make_task(pool)
    r = await send(client, tid, "hello")
    assert r.status_code == 503 and r.json() == {"detail": "LLM is not configured (add an API key on the Settings page or set LLM_API_KEY)"}
    assert (await client.get(url(tid, "/sessions"))).json()["sessions"] == []
    st = (await client.get(url(tid, "/status"))).json()
    assert st["available"] is False and st["reason"] == "No LLM API key is configured" and st["model"] is None
    # reading and managing sessions still works without a key
    assert (await client.post(url(tid, "/sessions"))).status_code == 201


# ------------------------------------------------------------------ busy, stop, status
async def test_busy_409_exactly_one_winner_and_session_rules(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("done")))]
    r1, r2 = await asyncio.gather(send(client, tid, "one"), send(client, tid, "two"))
    assert sorted([r1.status_code, r2.status_code]) == [202, 409]
    win, lose = (r1, r2) if r1.status_code == 202 else (r2, r1)
    assert lose.json() == {"detail": BUSY}
    sid = win.json()["session_id"]
    listing = (await client.get(url(tid, "/sessions"))).json()
    assert [s["id"] for s in listing["sessions"]] == [sid]  # the loser did not create a stray session
    assert listing["sessions"][0]["turns"] == 1 and listing["sessions"][0]["running"] is True
    await gate.reached.wait()

    st = (await client.get(url(tid, "/status"))).json()
    assert st["running"] is True and st["session_id"] == sid and isinstance(st["started_at"], str)
    other = await client.post(url(tid, "/sessions"))  # creating a session is always allowed
    assert other.status_code == 201 and other.json()["running"] is False
    assert (await send(client, tid, "three")).status_code == 409
    assert (await send(client, tid, "four", session_id=other.json()["id"])).status_code == 409  # one turn per TASK
    refused = await client.delete(url(tid, f"/sessions/{sid}"))
    assert refused.status_code == 409 and "detail" in refused.json()
    assert (await client.delete(url(tid, f"/sessions/{other.json()['id']}"))).json() == {"ok": True}

    gate.release.set()
    await idle(tid)
    assert (await client.get(url(tid, "/status"))).json()["running"] is False
    assert [m["kind"] for m in (await msgs(client, tid, sid))["messages"]] == ["user", "text", "result"]
    assert (await client.delete(url(tid, f"/sessions/{sid}"))).json() == {"ok": True}  # allowed once idle
    assert (await client.get(url(tid, "/sessions"))).json()["sessions"] == []


async def test_stop_then_next_message_works(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    assert (await client.post(url(tid, "/stop"))).json() == {"status": "idle"}
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("never")))]
    sid = (await send(client, tid, "a long question")).json()["session_id"]
    await gate.reached.wait()
    assert (await client.post(url(tid, "/stop"))).json() == {"status": "stopping"}
    await idle(tid)
    rows = (await msgs(client, tid, sid))["messages"]
    assert [m["kind"] for m in rows] == ["user", "result"]
    assert (rows[-1]["summary"], rows[-1]["is_error"]) == ("stopped", False)
    assert (await client.get(url(tid, "/status"))).json()["running"] is False
    assert (await client.post(url(tid, "/stop"))).json() == {"status": "idle"}
    fake_llm.steps = [resp(text("works again"))]
    r = await send(client, tid, "second try")
    assert r.status_code == 202 and r.json()["session_id"] == sid
    await idle(tid)
    kinds = [m["kind"] for m in (await msgs(client, tid, sid))["messages"]]
    assert kinds == ["user", "result", "user", "text", "result"]


async def test_status_shape_never_leaks_key_or_url(client, pool, fake_llm, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://gateway.example.invalid/v1")
    tid = await make_task(pool)
    r = await client.get(url(tid, "/status"))
    assert r.json() == {"available": True, "reason": None, "running": False, "session_id": None, "started_at": None,
                        "model": {"format": "anthropic", "name": "test-model-1"}}
    assert "unit-test-key" not in r.text and "gateway.example" not in r.text
    monkeypatch.setenv("LLM_FORMAT", "OpenAI")
    assert (await client.get(url(tid, "/status"))).json()["model"] == {"format": "openai", "name": "test-model-1"}
    monkeypatch.delenv("LLM_API_KEY")
    r = await client.get(url(tid, "/status"))
    assert r.json() == {"available": False, "reason": "No LLM API key is configured", "running": False, "session_id": None,
                        "started_at": None, "model": None}


# ------------------------------------------------------------------ mentions
async def test_mentions_are_expanded_for_the_model_and_errors_map_to_400(client, pool, fake_llm, chat_tools, mentions_stub):
    tid = await make_task(pool)
    fake_llm.steps = [resp(text("a1"))]
    plain = await send(client, tid, "no mentions here")
    await idle(tid)
    assert plain.status_code == 202 and mentions_stub.calls == []  # only messages containing "@[" are expanded

    refs = [{"kind": "goal", "id": 7, "label": "Find the banner"}]
    mentions_stub.result = type(mentions_stub).Expanded("see @[goal#7 Find the banner]\n\n[Snapshot] {...}", refs)
    fake_llm.steps = [resp(text("a2"))]
    r = await send(client, tid, "see @[goal#7 Find the banner]")
    assert r.status_code == 202 and mentions_stub.calls == [(tid, "see @[goal#7 Find the banner]")]
    await idle(tid)
    assert fake_llm.calls[-1]["messages"][-1] == {"role": "user", "content": "see @[goal#7 Find the banner]\n\n[Snapshot] {...}"}
    user_rows = [m for m in (await msgs(client, tid, r.json()["session_id"]))["messages"] if m["kind"] == "user"]
    user_row = user_rows[1]
    assert user_row["detail"] == "see @[goal#7 Find the banner]"
    assert user_row["metadata"] == {"llm_text": "see @[goal#7 Find the banner]\n\n[Snapshot] {...}",
                                    "mentions": [{"kind": "goal", "id": "7", "label": "Find the banner"}]}

    mentions_stub.error = mentions_stub.MentionError("Referenced goal #9 does not exist in this task; remove it and select again")
    before = len((await client.get(url(tid, "/sessions"))).json()["sessions"])
    bad = await send(client, tid, "@[goal#9 gone]")
    assert bad.status_code == 400
    assert bad.json() == {"detail": "Referenced goal #9 does not exist in this task; remove it and select again"}
    assert len((await client.get(url(tid, "/sessions"))).json()["sessions"]) == before
    assert not manager.is_busy(tid)


async def test_message_with_token_syntax_but_no_mentions_module_is_plain_text(client, pool, fake_llm, chat_tools, monkeypatch):
    monkeypatch.setitem(sys.modules, "app.chat.mentions", None)  # as if the module did not exist yet
    tid = await make_task(pool)
    fake_llm.steps = [resp(text("fine"))]
    r = await send(client, tid, "look at @[goal#1 something]")
    assert r.status_code == 202
    await idle(tid)
    assert fake_llm.calls[0]["messages"] == [{"role": "user", "content": "look at @[goal#1 something]"}]
    assert (await msgs(client, tid, r.json()["session_id"]))["messages"][0]["metadata"] is None


async def test_real_mentions_and_real_toolset_end_to_end(client, pool, fake_llm):
    """Backend-B's real modules (no stubs): expand a mention, run get_task and list_goals through the turn engine."""
    tid = await make_task(pool, "End to end")
    goal = (await svc.add_goals(pool, tid, ["Find the banner", "Second goal"]))[0]
    token = f"@[goal#{goal['id']} Find the banner]"
    fake_llm.steps = [
        resp(text("Checking."), use("a", "get_task"), use("b", "list_goals"), use("c", "no_such_tool"), usage=(50, 5)),
        resp(text("The first goal is unmet."), usage=(60, 6)),
    ]
    r = await send(client, tid, f"Why is {token} unmet?")
    assert r.status_code == 202, r.text
    await idle(tid)
    sent = fake_llm.calls[0]["messages"][-1]["content"]
    assert sent.startswith(f"Why is {token} unmet?") and "Snapshot of records referenced" in sent and "Find the banner" in sent
    assert {t["name"] for t in fake_llm.calls[0]["tools"]} >= {"get_task", "list_goals", "list_events", "Read"}
    rows = (await msgs(client, tid, r.json()["session_id"]))["messages"]
    results = {m["tool_use_id"]: m for m in rows if m["kind"] == "tool_result"}
    assert results["a"]["is_error"] is False and "End to end" in results["a"]["detail"]
    assert results["b"]["is_error"] is False and "Second goal" in results["b"]["detail"]
    assert results["c"]["is_error"] is True
    assert rows[0]["metadata"]["mentions"] == [{"kind": "goal", "id": str(goal["id"]), "label": "Find the banner"}]
    assert rows[-1]["summary"] == "completed" and rows[-1]["input_tokens"] == 110
    # no task_events rows were written by the read tools
    kinds = {e["kind"] for e in await svc.list_events(pool, tid)}
    assert "tool_call" not in kinds
    bad = await send(client, tid, "and @[goal#999999 nope]?")
    assert bad.status_code == 400 and "does not exist in this task" in bad.json()["detail"]


# ------------------------------------------------------------------ lifespan wiring
async def test_lifespan_recovers_interrupted_turns_and_stops_running_ones(pool, fake_llm, chat_tools, monkeypatch):
    from app import main

    async def init_db():  # the schema is already applied by conftest; do not run DDL in the middle of the session
        return pool

    async def close_db():
        return None
    tid = await make_task(pool)
    recover = manager.recover_interrupted

    async def recover_mine(p):  # the test database is shared: only touch this test's own task
        return await recover(p, task_ids=[tid])
    monkeypatch.setattr(main, "init_db", init_db)
    monkeypatch.setattr(main, "close_db", close_db)
    monkeypatch.setattr(main, "_optional", lambda module: None)  # no task runner in this test
    monkeypatch.setattr(manager, "recover_interrupted", recover_mine)
    sid = int((await service.create_session(pool, tid))["id"])
    await service.add_user_message(pool, tid, sid, "interrupted by a crash", "interrupted by a crash")
    live_sid = int((await service.create_session(pool, tid))["id"])
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("never")))]
    async with main.app.router.lifespan_context(main.app):
        rows = await rows_of(pool, sid)  # startup closed the turn that a crash left open
        assert [r["kind"] for r in rows] == ["user", "result"] and rows[1]["summary"] == "interrupted"
        await manager.start_turn(pool, tid, live_sid, "still running at shutdown", "still running at shutdown")
        await gate.reached.wait()
    assert not manager.is_busy(tid)  # shutdown cancelled the turn and let it write its result row
    rows = await rows_of(pool, live_sid)
    assert [r["kind"] for r in rows] == ["user", "result"]
    assert (rows[1]["summary"], rows[1]["detail"]) == ("stopped", "Server shutting down")
