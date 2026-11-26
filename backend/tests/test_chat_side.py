"""Side questions (/btw, CONTRACT5): engine, HTTP API, context building and wiring. The LLM is always a fake."""
# ruff: noqa: F401, F811  (pytest fixtures are imported by name and used as arguments)
import asyncio
import itertools
import os
from datetime import datetime
from pathlib import Path

import pytest
from support.chat_fixtures import (
    Gate,
    blocked,
    chat_tools,
    client,
    fake_llm,
    llm_key,
    make_task,
    pool,
    resp,
    text,
    thinking,
)

from app.chat import manager, service, side
from app.runner.llm import LLMError
from app.tasks import service as svc

_ids = itertools.count(1)


@pytest.fixture(autouse=True)
async def _stop_side_questions(pool):
    """Never leave an answer task running into the next test (runs before the pool is closed)."""
    yield
    await side.shutdown()


def surl(tid, sid, path=""):
    return f"/api/tasks/{tid}/chat/sessions/{sid}/side-questions{path}"


async def new_session(client, tid) -> str:
    r = await client.post(f"/api/tasks/{tid}/chat/sessions")
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def ask(client, tid, sid, question="What is the status?", rid=None):
    return await client.post(surl(tid, sid), json={"question": question, "client_request_id": rid or f"req-{next(_ids)}"})


async def items(client, tid, sid, query="") -> dict:
    r = await client.get(surl(tid, sid) + query)
    assert r.status_code == 200, r.text
    return r.json()


async def settle(sid) -> None:
    assert await side.wait_idle(int(sid)), "the side question did not finish"


async def only_item(client, tid, sid) -> dict:
    page = await items(client, tid, sid)
    assert len(page["items"]) == 1, page
    return page["items"][0]


async def chat_row_count(pool, tid) -> int:
    return await pool.fetchval("SELECT count(*) FROM chat_messages WHERE task_id = $1", tid)


async def add_turn(pool, tid, sid, n, user, tool_result="", answer="", mentions=None, llm_text=None):
    """Persist one finished turn of the main conversation (rows only, no LLM)."""
    await service.add_user_message(pool, tid, sid, user, llm_text or user, mentions)
    await service.add_message(pool, sid, tid, n, "thinking", step=1, detail=f"private reasoning {n}")
    await service.add_message(pool, sid, tid, n, "tool_use", step=1, tool_name="get_task", tool_use_id=f"tu{n}",
                              summary="get_task {}", detail="{}")
    await service.add_message(pool, sid, tid, n, "tool_result", step=1, tool_name="get_task", tool_use_id=f"tu{n}",
                              detail=tool_result or '{"ok": true}')
    await service.add_message(pool, sid, tid, n, "text", step=2, detail=answer or f"answer number {n}")
    await service.add_message(pool, sid, tid, n, "result", summary="completed")


# ------------------------------------------------------------------ happy path
async def test_ask_returns_202_then_completes_with_answer_tokens_and_model(client, pool, fake_llm):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("It is **fine**."), usage=(1234, 56)))]
    r = await ask(client, tid, sid, "  How is it going?  ", "req-1")
    assert r.status_code == 202
    q = r.json()
    assert set(q) == {"id", "session_id", "task_id", "client_request_id", "question", "answer", "status", "error",
                      "model", "context_at", "input_tokens", "output_tokens", "created_at", "finished_at"}
    assert (q["status"], q["answer"], q["error"], q["finished_at"]) == ("running", "", "", None)
    assert (q["question"], q["client_request_id"], q["model"]) == ("How is it going?", "req-1", "test-model-1")
    assert (q["session_id"], q["task_id"], q["input_tokens"], q["output_tokens"]) == (sid, str(tid), 0, 0)
    assert isinstance(q["id"], str) and datetime.fromisoformat(q["created_at"]) and datetime.fromisoformat(q["context_at"])
    await gate.reached.wait()
    assert await items(client, tid, sid) == {"items": [q], "has_more": False, "running": True}

    gate.release.set()
    await settle(sid)
    page = await items(client, tid, sid)
    done = page["items"][0]
    assert (page["has_more"], page["running"]) == (False, False)
    assert (done["id"], done["status"], done["answer"], done["error"]) == (q["id"], "completed", "It is **fine**.", "")
    assert (done["input_tokens"], done["output_tokens"], done["model"]) == (1234, 56, "test-model-1")
    assert datetime.fromisoformat(done["finished_at"]) and datetime.fromisoformat(done["context_at"])
    assert fake_llm.calls[0]["kw"] == {"max_tokens": 2048}


async def test_the_model_gets_one_plain_message_with_digest_transcript_and_earlier_answers(client, pool, fake_llm):
    tid = await make_task(pool, "Scan of staging")
    goals = await svc.add_goals(pool, tid, ["Find the admin panel", "Report the version"])
    await svc.set_goal_met(pool, tid, int(goals[0]["id"]), "found at /admin")
    await pool.execute("INSERT INTO task_findings (task_id, name, severity, summary) VALUES "
                       "($1, 'Exposed admin panel', 'high', 'The admin panel is reachable without auth')", tid)
    await pool.execute("INSERT INTO task_facts (task_id, summary) VALUES ($1, 'Server is nginx 1.18')", tid)
    await svc.add_event(pool, tid, "tool_call", "Bash", {"command": "curl -s http://stage/admin"},
                        {"ok": True, "output": "HTTP 200"}, run_no=1, step=2)
    await svc.add_event(pool, tid, "tool_call", "WebFetch", {"url": "http://stage/x"},
                        {"ok": False, "error": "timeout"}, run_no=1, step=3)
    sid = await new_session(client, tid)
    mention = [{"kind": "goal", "id": str(goals[0]["id"]), "label": "Find the admin panel"}]
    await add_turn(pool, tid, int(sid), 1, "Why was the admin panel found?", answer="Because /admin answered with HTTP 200.",
                   mentions=mention, llm_text="Why was the admin panel found?\n\n[Snapshot of records referenced by the user]")

    fake_llm.steps = [resp(text("First answer")), resp(text("Second answer"))]
    assert (await ask(client, tid, sid, "First question")).status_code == 202
    await settle(sid)
    assert (await ask(client, tid, sid, "Second question")).status_code == 202
    await settle(sid)

    call = fake_llm.calls[1]
    assert call["tools"] == [] and "side-channel assistant" in call["system"]
    assert len(call["messages"]) == 1 and call["messages"][0]["role"] == "user" and isinstance(call["messages"][0]["content"], str)
    body = call["messages"][0]["content"]
    assert body.startswith("<context>\n## Task digest\n") and body.endswith("Question: Second question")
    assert ("</context>\n\nThis is an independent side question. The review agent may still be working. Answer concisely "
            "using only the context above. You have no tools.\n\nQuestion: ") in body
    for expected in (
        f"Task #{tid}: Scan of staging", "Goal: review me", "Status: created", "Goals met: 1 of 2",
        "- #" + goals[0]["id"] + " [met] Find the admin panel | evidence: found at /admin",
        "[unmet] Report the version", "[high] Exposed admin panel: The admin panel is reachable without auth",
        "Server is nginx 1.18", "- run 1 step 2 Bash ok: curl -s http://stage/admin -> HTTP 200",
        "- run 1 step 3 WebFetch failed: http://stage/x -> timeout",
        ("## Conversation so far\nUser: Why was the admin panel found?\nTool call: get_task {}\n"
         'Tool result (get_task, ok): {"ok": true}\nAssistant: Because /admin answered with HTTP 200.'),
        "## Earlier side questions\nQ: First question\nA: First answer",
    ):
        assert expected in body, expected
    assert "private reasoning" not in body and "[Snapshot" not in body.split("</context>")[0]  # no thinking, no snapshots
    assert "Q: Second question" not in body  # the question being answered is not "earlier"
    first = fake_llm.calls[0]["messages"][0]["content"]
    assert "## Earlier side questions\n(none)" in first


async def test_side_question_leaves_the_main_conversation_and_busy_slot_alone(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    await add_turn(pool, tid, int(sid), 1, "Earlier question")
    rows_before = await chat_row_count(pool, tid)
    sessions_before = (await client.get(f"/api/tasks/{tid}/chat/sessions")).json()
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("aside")))]
    assert (await ask(client, tid, sid)).status_code == 202
    await gate.reached.wait()
    assert not manager.is_busy(tid) and manager.running_session(tid) is None
    status = (await client.get(f"/api/tasks/{tid}/chat/status")).json()
    assert (status["running"], status["session_id"]) == (False, None)
    gate.release.set()
    await settle(sid)
    assert await chat_row_count(pool, tid) == rows_before
    assert (await client.get(f"/api/tasks/{tid}/chat/sessions")).json() == sessions_before
    fake_llm.steps = [resp(text("main answer"))]  # the main chat still accepts a message right away
    assert (await client.post(f"/api/tasks/{tid}/chat", json={"message": "hello", "session_id": sid})).status_code == 202
    assert await manager.wait_idle(tid)


async def test_works_while_the_main_turn_is_running(client, pool, fake_llm, chat_tools):
    tid = await make_task(pool)
    main_gate = Gate.new()
    fake_llm.steps = [blocked(main_gate, resp(text("main answer"))), resp(text("side answer"), usage=(7, 3))]
    r = await client.post(f"/api/tasks/{tid}/chat", json={"message": "Summarize please"})
    assert r.status_code == 202
    sid = r.json()["session_id"]
    await main_gate.reached.wait()
    assert (await client.post(f"/api/tasks/{tid}/chat", json={"message": "again"})).status_code == 409  # main is busy

    assert (await ask(client, tid, sid, "quick aside")).status_code == 202
    await settle(sid)
    done = await only_item(client, tid, sid)
    assert (done["status"], done["answer"], done["input_tokens"], done["output_tokens"]) == ("completed", "side answer", 7, 3)
    assert manager.is_busy(tid)  # the main turn is still working
    body = fake_llm.calls[1]["messages"][0]["content"]
    assert "User: Summarize please" in body and side.STILL_WORKING in body
    assert [m["kind"] for m in (await client.get(f"/api/tasks/{tid}/chat/sessions/{sid}/messages")).json()["messages"]] == ["user"]

    main_gate.release.set()
    assert await manager.wait_idle(tid)
    kinds = [m["kind"] for m in (await client.get(f"/api/tasks/{tid}/chat/sessions/{sid}/messages")).json()["messages"]]
    assert kinds == ["user", "text", "result"]  # the side answer never became a chat row
    assert (await only_item(client, tid, sid))["status"] == "completed"


# ------------------------------------------------------------------ idempotency, limits
async def test_idempotent_replay_and_conflicting_replay(client, pool, fake_llm):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("once")))]
    first = await ask(client, tid, sid, "Same question", "req-same")
    assert first.status_code == 202
    again = await ask(client, tid, sid, "  Same question  ", "req-same")  # replay while it is still running
    assert again.status_code == 200 and again.json() == first.json()
    other = await ask(client, tid, sid, "A different question", "req-same")
    assert other.status_code == 409 and "client_request_id" in other.json()["detail"]
    gate.release.set()
    await settle(sid)
    later = await ask(client, tid, sid, "Same question", "req-same")  # replay after completion
    assert later.status_code == 200 and (later.json()["status"], later.json()["answer"]) == ("completed", "once")
    assert len(fake_llm.calls) == 1 and len((await items(client, tid, sid))["items"]) == 1
    fake_llm.steps = [resp(text("two"))]
    other_session = await new_session(client, tid)  # the same id in another session is another request
    assert (await ask(client, tid, other_session, "Same question", "req-same")).status_code == 202
    await settle(other_session)


async def test_one_running_question_per_session_but_other_sessions_are_free(client, pool, fake_llm):
    tid = await make_task(pool)
    s1, s2 = await new_session(client, tid), await new_session(client, tid)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("a"))), blocked(gate, resp(text("b")))]
    assert (await ask(client, tid, s1, "first")).status_code == 202
    busy = await ask(client, tid, s1, "second")
    assert busy.status_code == 409 and busy.json() == {"detail": "A side question is already being answered in this session"}
    assert (await ask(client, tid, s2, "other session")).status_code == 202
    page = await items(client, tid, s1)
    assert page["running"] is True and [i["question"] for i in page["items"]] == ["first"]  # the refused one left no row
    gate.release.set()
    assert await side.wait_idle()
    fake_llm.steps.append(resp(text("c")))
    assert (await ask(client, tid, s1, "third")).status_code == 202  # the slot is free again
    await settle(s1)
    assert [i["status"] for i in (await items(client, tid, s1))["items"]] == ["completed", "completed"]


async def test_at_most_four_side_questions_run_at_once(client, pool, fake_llm):
    tid = await make_task(pool)
    sids = [await new_session(client, tid) for _ in range(5)]
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text(f"a{i}"))) for i in range(5)]
    for i, s in enumerate(sids[:4]):
        assert (await ask(client, tid, s, f"q{i}")).status_code == 202
    refused = await ask(client, tid, sids[4], "fifth")
    assert refused.status_code == 429 and refused.json() == {"detail": "Too many side questions are running; try again shortly"}
    assert (await items(client, tid, sids[4]))["items"] == [] and side.running_count() == 4
    gate.release.set()
    assert await side.wait_idle()
    assert (await ask(client, tid, sids[4], "fifth")).status_code == 202
    await settle(sids[4])


# ------------------------------------------------------------------ cancel, clear, delete session
async def test_cancel_stops_the_answer_and_frees_the_slot(client, pool, fake_llm):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    gate = Gate.new()  # never released: only cancelling can end this call
    fake_llm.steps = [blocked(gate, resp(text("never")))]
    q = (await ask(client, tid, sid, "a long one")).json()
    await gate.reached.wait()
    r = await client.post(surl(tid, sid, f"/{q['id']}/cancel"))
    assert r.status_code == 200 and r.json() == {"cancelled": True}
    row = await only_item(client, tid, sid)
    assert (row["status"], row["answer"], row["error"]) == ("cancelled", "", "") and row["finished_at"]
    assert not side.is_running(int(sid)) and (await items(client, tid, sid))["running"] is False
    assert (await client.post(surl(tid, sid, f"/{q['id']}/cancel"))).json() == {"cancelled": False}  # already stopped
    assert (await client.post(surl(tid, sid, "/987654321/cancel"))).status_code == 404

    fake_llm.steps = [resp(text("fresh"))]
    nxt = await ask(client, tid, sid, "next one")  # the slot was free right after the cancel
    assert nxt.status_code == 202
    await settle(sid)
    done = (await items(client, tid, sid))["items"][-1]
    assert done["status"] == "completed"
    assert (await client.post(surl(tid, sid, f"/{done['id']}/cancel"))).json() == {"cancelled": False}  # not running
    assert (await items(client, tid, sid))["items"][-1]["answer"] == "fresh"


async def test_clear_deletes_all_rows_and_cancels_the_running_one(client, pool, fake_llm):
    tid = await make_task(pool)
    sid, other = await new_session(client, tid), await new_session(client, tid)
    gate = Gate.new()
    fake_llm.steps = [resp(text("one")), resp(text("two")), resp(text("elsewhere")), blocked(gate, resp(text("never")))]
    for question in ("q1", "q2"):
        assert (await ask(client, tid, sid, question)).status_code == 202
        await settle(sid)
    assert (await ask(client, tid, other, "other session")).status_code == 202
    await settle(other)
    assert (await ask(client, tid, sid, "q3")).status_code == 202
    await gate.reached.wait()

    r = await client.delete(surl(tid, sid))
    assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 3}
    assert await items(client, tid, sid) == {"items": [], "has_more": False, "running": False}
    assert not side.is_running(int(sid))
    assert await pool.fetchval("SELECT count(*) FROM chat_side_questions WHERE session_id = $1", int(sid)) == 0
    assert len((await items(client, tid, other))["items"]) == 1  # other sessions are untouched
    assert (await client.delete(surl(tid, sid))).json() == {"ok": True, "deleted": 0}


async def test_deleting_a_chat_session_cancels_its_side_question(client, pool, fake_llm, chat_tools):
    tid, other_task = await make_task(pool), await make_task(pool)
    s_side, s_main = await new_session(client, tid), await new_session(client, tid)
    side_gate, main_gate, aside_gate = Gate.new(), Gate.new(), Gate.new()
    fake_llm.steps = [blocked(side_gate, resp(text("never"))), blocked(main_gate, resp(text("main"))),
                      blocked(aside_gate, resp(text("never")))]
    q = (await ask(client, tid, s_side, "running while the session is deleted")).json()
    await side_gate.reached.wait()
    # a wrong task id is a 404 and cancels nothing
    assert (await client.delete(f"/api/tasks/{other_task}/chat/sessions/{s_side}")).status_code == 404
    assert side.is_running(int(s_side))
    # a session whose MAIN turn runs is refused (409) and keeps its side question
    assert (await client.post(f"/api/tasks/{tid}/chat", json={"message": "work", "session_id": s_main})).status_code == 202
    await main_gate.reached.wait()
    assert (await ask(client, tid, s_main, "aside during main")).status_code == 202
    await aside_gate.reached.wait()
    assert (await client.delete(f"/api/tasks/{tid}/chat/sessions/{s_main}")).status_code == 409
    assert side.is_running(int(s_main))

    r = await client.delete(f"/api/tasks/{tid}/chat/sessions/{s_side}")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert not side.is_running(int(s_side))
    assert await pool.fetchval("SELECT count(*) FROM chat_side_questions WHERE id = $1", int(q["id"])) == 0  # cascade
    assert (await client.get(surl(tid, s_side))).status_code == 404
    main_gate.release.set()
    aside_gate.release.set()
    assert await manager.wait_idle(tid) and await side.wait_idle()


# ------------------------------------------------------------------ failures
async def test_llm_error_is_stored_as_a_capped_failure_without_secrets(client, pool, fake_llm, llm_key):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    fake_llm.steps = [LLMError(f"LLM HTTP 401: bad credentials {llm_key} rejected " + "z" * 900), RuntimeError("boom")]
    for _ in range(2):  # the slot is released after a failure, so the second one is accepted
        assert (await ask(client, tid, sid)).status_code == 202
        await settle(sid)
    first, second = (await items(client, tid, sid))["items"]
    assert (first["status"], first["answer"]) == ("failed", "") and first["finished_at"]
    assert len(first["error"]) == 500 and first["error"].startswith("LLM HTTP 401: bad credentials ***")
    assert llm_key not in first["error"]
    assert (second["status"], second["error"]) == ("failed", "RuntimeError: boom")


@pytest.mark.parametrize("response", [resp(), resp(text("  \n")),
                                      resp(thinking("only thinking"))])
async def test_a_model_answer_without_text_fails(client, pool, fake_llm, response):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    fake_llm.steps = [response]
    assert (await ask(client, tid, sid)).status_code == 202
    await settle(sid)
    row = await only_item(client, tid, sid)
    assert (row["status"], row["answer"], row["error"]) == ("failed", "", "The model returned no answer")
    assert (row["input_tokens"], row["output_tokens"]) == (10, 5)  # the call was made, so its usage is kept


async def test_timeout_fails_the_question_and_frees_the_slot(client, pool, fake_llm, monkeypatch):
    monkeypatch.setenv("CHAT_SIDE_TIMEOUT", "0.3")
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    gate = Gate.new()  # never released
    fake_llm.steps = [blocked(gate, resp(text("too late")))]
    assert (await ask(client, tid, sid)).status_code == 202
    await settle(sid)
    row = await only_item(client, tid, sid)
    assert (row["status"], row["answer"], row["error"]) == ("failed", "", "Timed out after 0.3 s") and row["finished_at"]
    assert not side.is_running(int(sid)) and (await items(client, tid, sid))["running"] is False


async def test_503_without_an_llm_key(client, pool, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    r = await ask(client, tid, sid)
    assert r.status_code == 503 and r.json() == {"detail": "LLM is not configured (add an API key on the Settings page or set LLM_API_KEY)"}
    assert await items(client, tid, sid) == {"items": [], "has_more": False, "running": False}  # reading still works


# ------------------------------------------------------------------ 404 and validation
async def test_unknown_or_mismatched_task_and_session_are_404(client, pool, fake_llm):
    t1, t2, gone = await make_task(pool), await make_task(pool), await make_task(pool)
    s1, s1b, s2, sg = (await new_session(client, t1), await new_session(client, t1), await new_session(client, t2),
                       await new_session(client, gone))
    fake_llm.steps = [resp(text("x"))]
    assert (await ask(client, t1, s1)).status_code == 202
    await settle(s1)
    qid = (await only_item(client, t1, s1))["id"]
    await svc.delete_task(pool, gone)  # soft delete
    big = "9" * 25
    calls = [
        client.get(surl(t2, s1)), client.get(surl(t1, 987654321)), client.get(surl(987654321, s1)),
        client.get(surl(gone, sg)), client.get(surl(big, s1)), client.get(surl(t1, big)),
        ask(client, t2, s1), ask(client, t1, 987654321), ask(client, gone, sg), ask(client, big, s1),
        client.delete(surl(t2, s1)), client.delete(surl(gone, sg)), client.delete(surl(t1, 987654321)),
        client.post(surl(t2, s1, f"/{qid}/cancel")),  # right question, wrong task
        client.post(surl(t1, s1b, f"/{qid}/cancel")),  # right question, wrong session
        client.post(surl(t1, s1, "/987654321/cancel")), client.post(surl(t1, s1, f"/{big}/cancel")),
        client.post(surl(gone, sg, f"/{qid}/cancel")),
    ]
    for r in await asyncio.gather(*calls):
        assert r.status_code == 404, (r.request.method, r.request.url, r.text)
    assert (await only_item(client, t1, s1))["id"] == qid  # nothing was cancelled or deleted
    assert (await items(client, t2, s2))["items"] == []


async def test_validation_errors_are_400_and_create_nothing(client, pool, fake_llm):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    bad_bodies = [
        {}, {"question": "x"}, {"client_request_id": "a"}, {"question": "", "client_request_id": "a"},
        {"question": " \n\t ", "client_request_id": "a"}, {"question": 5, "client_request_id": "a"},
        {"question": None, "client_request_id": "a"}, {"question": "x" * 4001, "client_request_id": "a"},
        {"question": "x", "client_request_id": ""}, {"question": "x", "client_request_id": "a" * 129},
        {"question": "x", "client_request_id": "has space"}, {"question": "x", "client_request_id": "a/b"},
        {"question": "x", "client_request_id": "café"}, {"question": "x", "client_request_id": 7},
        {"question": "x", "client_request_id": "line\nbreak"},
    ]
    for body in bad_bodies:
        r = await client.post(surl(tid, sid), json=body)
        assert r.status_code == 400 and r.json()["detail"], body
    assert (await client.post(surl(tid, sid))).status_code == 400  # no body at all
    assert await items(client, tid, sid) == {"items": [], "has_more": False, "running": False}
    assert fake_llm.calls == []

    fake_llm.steps = [resp(text("ok1")), resp(text("ok2"))]  # the limits themselves are valid
    long_id = "A.b_c:d-" + "z" * 120
    r = await client.post(surl(tid, sid), json={"question": "  " + "x" * 4000 + "  ", "client_request_id": long_id})
    assert r.status_code == 202 and len(r.json()["question"]) == 4000 and r.json()["client_request_id"] == long_id
    await settle(sid)
    assert (await ask(client, tid, sid, "q")).status_code == 202
    await settle(sid)


async def test_list_pages_are_ascending_and_limits_are_clamped(client, pool, fake_llm):
    tid = await make_task(pool)
    sid = await new_session(client, tid)
    fake_llm.steps = [resp(text(f"a{i}")) for i in range(3)]
    for i in range(3):
        assert (await ask(client, tid, sid, f"question {i}")).status_code == 202
        await settle(sid)
    ids = [i["id"] for i in (await items(client, tid, sid))["items"]]
    assert len(ids) == 3 and ids == sorted(ids, key=int)
    latest = await items(client, tid, sid, "?limit=2")
    assert [i["id"] for i in latest["items"]] == ids[1:] and latest["has_more"] is True
    older = await items(client, tid, sid, f"?before_id={ids[1]}&limit=2")
    assert [i["id"] for i in older["items"]] == ids[:1] and older["has_more"] is False
    assert len((await items(client, tid, sid, "?limit=0"))["items"]) == 1  # clamped to 1..100, never an error
    assert len((await items(client, tid, sid, "?limit=99999"))["items"]) == 3
    assert (await items(client, tid, sid, "?before_id=-5"))["items"] == []
    assert len((await items(client, tid, sid, "?before_id=&limit=20"))["items"]) == 3  # empty values count as absent
    assert len((await items(client, tid, sid, "?limit="))["items"]) == 3
    assert (await client.get(surl(tid, sid) + "?before_id=abc")).status_code == 422
    assert (await client.get(surl(tid, sid) + "?limit=1.5")).status_code == 422


# ------------------------------------------------------------------ mentions
async def test_mentions_are_expanded_for_the_model_but_the_stored_question_stays_raw(client, pool, fake_llm):
    tid, other_task = await make_task(pool), await make_task(pool)
    sid = await new_session(client, tid)
    goal = (await svc.add_goals(pool, tid, ["Find the banner"]))[0]
    foreign = (await svc.add_goals(pool, other_task, ["Not yours"]))[0]
    question = f"Why is @[goal#{goal['id']} Find the banner] unmet?"
    fake_llm.steps = [resp(text("because"))]
    r = await ask(client, tid, sid, question)
    assert r.status_code == 202 and r.json()["question"] == question
    await settle(sid)
    sent = fake_llm.calls[0]["messages"][0]["content"]
    assert f"Question: {question}\n\n[Snapshot of records referenced by the user]" in sent
    assert '"text": "Find the banner"' in sent
    assert (await only_item(client, tid, sid))["question"] == question  # stored raw
    for bad in ("and @[goal#99999999 nope]?", f"@[goal#{foreign['id']} Not yours]"):
        r = await ask(client, tid, sid, bad)
        assert r.status_code == 400 and "does not exist in this task" in r.json()["detail"]
    assert len((await items(client, tid, sid))["items"]) == 1 and not side.is_running(int(sid))


# ------------------------------------------------------------------ context
async def test_context_is_cut_oldest_turns_first_and_keeps_the_digest_and_the_last_turn(client, pool, monkeypatch):
    tid = await make_task(pool, "Big session")
    sid = int(await new_session(client, tid))
    for n in range(1, 7):
        await add_turn(pool, tid, sid, n, f"question number {n} " + "u" * 400, tool_result=f"result {n} " + "r" * 3000)
    task = await svc.get_task(pool, tid)

    full, taken_at = await side.build_context(pool, task, sid)  # default cap: everything fits
    assert taken_at.tzinfo is not None and side.OMITTED not in full and "question number 1" in full
    line = next(ln for ln in full.splitlines() if ln.startswith("Tool result (get_task, ok): result 1 "))
    assert len(line) == len("Tool result (get_task, ok): ") + 600  # tool results are cut to 600 characters

    monkeypatch.setenv("CHAT_SIDE_CONTEXT_CHARS", "2500")
    small, _ = await side.build_context(pool, task, sid)
    assert len(small) <= 2500 and len(small) < len(full)
    assert small.startswith("## Task digest\n") and f"Task #{tid}: Big session" in small
    assert "question number 6" in small and "answer number 6" in small  # the last turn is kept
    assert "question number 1" not in small
    assert "## Conversation so far\n" + side.OMITTED + "\n\nUser: " in small

    monkeypatch.setenv("CHAT_SIDE_CONTEXT_CHARS", "100")  # absurdly small: digest and last turn stay anyway
    tiny, _ = await side.build_context(pool, task, sid)
    assert f"Task #{tid}: Big session" in tiny and "question number 6" in tiny and "question number 5" not in tiny
    assert tiny.endswith("## Earlier side questions\n(none)")


# ------------------------------------------------------------------ recovery and wiring
async def test_recover_interrupted_marks_running_rows_and_skips_live_ones(client, pool, fake_llm):
    tid = await make_task(pool)
    s1, s2, s3, s4 = [await new_session(client, tid) for _ in range(4)]
    for sid, rid, status in ((s1, "r1", "running"), (s2, "r2", "running"), (s3, "r3", "completed")):
        await pool.execute("INSERT INTO chat_side_questions (session_id, task_id, client_request_id, question, status) "
                           "VALUES ($1, $2, $3, 'q', $4)", int(sid), tid, rid, status)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("alive")))]
    live = (await ask(client, tid, s4, "live one")).json()  # a question of THIS process must be left alone
    await gate.reached.wait()

    assert await side.recover_interrupted(pool, task_ids=[tid]) == 2
    rows = {r["client_request_id"]: r for r in await pool.fetch("SELECT * FROM chat_side_questions WHERE task_id = $1", tid)}
    for rid in ("r1", "r2"):
        assert rows[rid]["status"] == "interrupted" and rows[rid]["finished_at"] is not None
        assert rows[rid]["error"] == "Interrupted by a server restart"
    assert (rows["r3"]["status"], rows["r3"]["error"]) == ("completed", "")
    assert rows[live["client_request_id"]]["status"] == "running"
    assert await side.recover_interrupted(pool, task_ids=[tid]) == 0  # idempotent
    assert (await items(client, tid, s1))["items"][0]["status"] == "interrupted"
    gate.release.set()
    await settle(s4)


async def test_lifespan_recovers_and_shutdown_interrupts_side_questions(pool, fake_llm, monkeypatch):
    from app import main

    async def init_db():  # the schema is already applied by conftest
        return pool

    async def close_db():
        return None
    tid = await make_task(pool)
    stale_sid = int((await service.create_session(pool, tid))["id"])
    live_sid = int((await service.create_session(pool, tid))["id"])
    await pool.execute("INSERT INTO chat_side_questions (session_id, task_id, client_request_id, question) "
                       "VALUES ($1, $2, 'stale', 'left running by a crash')", stale_sid, tid)
    recover_side, recover_chat = side.recover_interrupted, manager.recover_interrupted

    async def side_mine(p):  # the test database is shared: only touch this test's own task
        return await recover_side(p, task_ids=[tid])

    async def chat_mine(p):
        return await recover_chat(p, task_ids=[tid])
    monkeypatch.setattr(main, "init_db", init_db)
    monkeypatch.setattr(main, "close_db", close_db)
    monkeypatch.setattr(main, "_optional", lambda module: None)  # no task runner in this test
    monkeypatch.setattr(side, "recover_interrupted", side_mine)
    monkeypatch.setattr(manager, "recover_interrupted", chat_mine)
    gate = Gate.new()
    fake_llm.steps = [blocked(gate, resp(text("never")))]
    async with main.app.router.lifespan_context(main.app):
        stale = await pool.fetchrow("SELECT * FROM chat_side_questions WHERE client_request_id = 'stale'")
        assert (stale["status"], stale["error"]) == ("interrupted", "Interrupted by a server restart")
        row, created = await side.ask(pool, tid, live_sid, "still running at shutdown", "req-live")
        assert created is True and row["status"] == "running"
        await gate.reached.wait()
    assert not side.is_running(live_sid)  # shutdown cancelled the answer and wrote its final state
    live = await pool.fetchrow("SELECT * FROM chat_side_questions WHERE client_request_id = 'req-live'")
    assert (live["status"], live["error"]) == ("interrupted", "Interrupted by a server restart") and live["finished_at"]


# ------------------------------------------------------------------ the scripted brain (tests/support/fake_llm_server.py)
@pytest.fixture
def brain(monkeypatch):
    """Load the fake server module without leaving its environment changes or the llm patch behind."""
    import importlib.util

    from app.runner import llm
    for key in ("LLM_API_KEY", "LLM_FORMAT", "LLM_MODEL", "DATA_DIR"):
        monkeypatch.setenv(key, os.environ.get(key, "unset"))  # records the current value, restored on teardown
    monkeypatch.setattr(llm, "call", llm.call)
    path = Path(__file__).parent / "support" / "fake_llm_server.py"
    spec = importlib.util.spec_from_file_location("fake_llm_server_side", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert llm.call is mod.call
    return mod


async def test_scripted_brain_answers_real_side_questions_and_honours_slow_and_fail(client, pool, brain):
    tid = await make_task(pool, "Brain demo")
    await pool.execute("INSERT INTO task_findings (task_id, name, severity, summary) VALUES "
                       "($1, 'Open redis', 'critical', 'no auth')", tid)
    sid = await new_session(client, tid)
    assert (await ask(client, tid, sid, "What stands out? Summary of the event list.")).status_code == 202
    await settle(sid)
    row = await only_item(client, tid, sid)
    assert row["status"] == "completed" and row["input_tokens"] > 0 and row["output_tokens"] > 0
    assert "**Side answer**" in row["answer"] and "> What stands out? Summary of the event list." in row["answer"]
    assert "finding #" in row["answer"] and "is rated CRITICAL: Open redis" in row["answer"]  # a real fact of the digest

    t2 = await make_task(pool, "Brain two")  # no findings in its context: the task status is the fact
    s2 = await new_session(client, t2)
    assert (await ask(client, t2, s2, "Status please")).status_code == 202
    await settle(s2)
    assert f'task #{t2} "Brain two" is **created**' in (await only_item(client, t2, s2))["answer"]

    assert (await ask(client, t2, s2, "please fail now")).status_code == 202
    await settle(s2)
    failed = (await items(client, t2, s2))["items"][-1]
    assert (failed["status"], failed["error"]) == ("failed", "simulated provider failure")

    assert (await ask(client, t2, s2, "a slow one")).status_code == 202  # sleeps 30 s: cancel it
    q = (await items(client, t2, s2))["items"][-1]
    assert q["status"] == "running"
    assert (await client.post(surl(t2, s2, f"/{q['id']}/cancel"))).json() == {"cancelled": True}
    assert (await items(client, t2, s2))["items"][-1]["status"] == "cancelled"
