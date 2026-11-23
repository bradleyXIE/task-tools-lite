"""Chat persistence layer: history rebuild, title rule, sessions, pagination, detail truncation."""
# ruff: noqa: F401, F811  (pytest fixtures are imported by name and used as arguments)
import asyncio
import itertools
import json

import pytest
from support.chat_fixtures import make_task, pool
from support.llm_validate import assert_valid_anthropic_messages

from app.chat import service

_ids = itertools.count(1000)


def row(turn, kind, step=None, detail="", name="", tid="", err=False, meta=None):
    """A stored chat row as a dict (ids ascend in creation order)."""
    return {"id": next(_ids), "turn": turn, "step": step, "kind": kind, "tool_name": name, "tool_use_id": tid,
            "is_error": err, "detail": detail, "metadata": meta}


def user(turn, text, meta=None):
    return row(turn, "user", detail=text, meta=meta)


def tool_step(turn, step, tid, name="get_task", args=None, out="ok", err=False, text=None):
    rows = [row(turn, "text", step, text)] if text else []
    rows.append(row(turn, "tool_use", step, json.dumps(args or {}), name, tid))
    if out is not None:
        rows.append(row(turn, "tool_result", step, out, name, tid, err))
    return rows


def final(turn, step, text):
    return row(turn, "text", step, text)


def roles(msgs):
    return [m["role"] for m in msgs]


# ------------------------------------------------------------------ build_history
def test_history_basic_shape():
    rows = [user(1, "hello"), *tool_step(1, 1, "A", args={"a": 1}, out="result-A", text="let me look"),
            final(1, 2, "answer 1"), user(2, "second"), final(2, 1, "answer 2"), user(3, "third")]
    h = service.build_history(rows, "third")
    assert_valid_anthropic_messages(h)
    assert roles(h) == ["user", "assistant", "user", "assistant", "user", "assistant", "user"]
    assert h[0]["content"] == "hello"
    assert h[1]["content"] == [{"type": "text", "text": "let me look"},
                               {"type": "tool_use", "id": "A", "name": "get_task", "input": {"a": 1}}]
    assert h[2]["content"] == [{"type": "tool_result", "tool_use_id": "A", "content": "result-A"}]
    assert h[3]["content"] == [{"type": "text", "text": "answer 1"}]
    assert h[-1] == {"role": "user", "content": "third"}


def test_history_never_replays_thinking_error_or_result_rows():
    rows = [user(1, "q"), row(1, "thinking", 1, "SECRET-REASONING"), final(1, 1, "answer"),
            row(1, "error", 1, "ERR-TEXT", err=True), row(1, "result", None, "RESULT-NOTE"), user(2, "next")]
    h = service.build_history(rows)
    assert_valid_anthropic_messages(h)
    dumped = json.dumps(h)
    assert "SECRET-REASONING" not in dumped and "ERR-TEXT" not in dumped and "RESULT-NOTE" not in dumped
    assert roles(h) == ["user", "assistant", "user"]


def test_history_repairs_interrupted_turns():
    rows = [
        user(1, "t1"), row(1, "tool_use", 1, "{}", "get_task", "X1"),                   # no tool_result stored
        user(2, "t2"), *tool_step(2, 1, "X2", text="calling"),                          # ends right after tool results
        user(3, "t3"),                                                                  # failed at the first LLM call
        user(4, "t4"),                                                                  # the current turn
    ]
    h = service.build_history(rows, "t4")
    assert_valid_anthropic_messages(h)
    assert roles(h) == ["user", "assistant", "user", "assistant",                      # turn 1
                        "user", "assistant", "user", "assistant",                      # turn 2
                        "user", "assistant",                                           # turn 3
                        "user"]                                                        # turn 4
    assert h[2]["content"] == [{"type": "tool_result", "tool_use_id": "X1", "content": "Interrupted", "is_error": True}]
    for i in (3, 7, 9):
        assert h[i]["content"] == [{"type": "text", "text": service.CLOSING_TEXT}]


def test_history_drops_empty_text_and_fills_empty_output():
    rows = [user(1, "q"), row(1, "text", 1, "   "), *tool_step(1, 1, "E1", out=""), final(1, 2, "done"), user(2, "n")]
    h = service.build_history(rows)
    assert_valid_anthropic_messages(h)
    assert h[1]["content"] == [{"type": "tool_use", "id": "E1", "name": "get_task", "input": {}}]
    assert h[2]["content"][0]["content"] == "(no output)"


def test_history_uses_llm_text_only_for_current_and_previous_turn():
    def meta(s):
        return json.dumps({"llm_text": s, "mentions": [{"kind": "goal", "id": "1", "label": "g"}]})

    rows = []
    for n in (1, 2, 3):
        rows += [user(n, f"raw {n}", meta(f"expanded {n}")), final(n, 1, f"answer {n}")]
    rows.append(user(4, "raw 4", meta("expanded 4")))
    h = service.build_history(rows)  # no override: the current turn also uses its llm_text
    users = [m["content"] for m in h if m["role"] == "user"]
    assert users == ["raw 1", "raw 2", "expanded 3", "expanded 4"]
    h2 = service.build_history(rows, "override text")
    assert [m["content"] for m in h2 if m["role"] == "user"][-1] == "override text"
    assert_valid_anthropic_messages(h)


def test_history_cuts_old_tool_results_but_not_recent_ones():
    big = "r" * 3000
    rows = []
    for n in (1, 2, 3, 4):
        rows += [user(n, f"q{n}"), *tool_step(n, 1, f"B{n}", out=big), final(n, 2, "ok")]
    rows.append(user(5, "q5"))
    h = service.build_history(rows)
    assert_valid_anthropic_messages(h)
    results = {b["tool_use_id"]: b["content"] for m in h if isinstance(m["content"], list)
               for b in m["content"] if b["type"] == "tool_result"}
    for old in ("B1", "B2", "B3"):  # turns 1-3 are older than the last two turns (4 and the current 5)
        assert results[old] == "r" * service.OLD_RESULT_CAP + "\n" + service.TRUNC_MARK
    assert results["B4"] == big


def test_history_budget_drops_oldest_turns_with_marker():
    rows = []
    for n in range(1, 7):
        rows += [user(n, f"question {n} " + "q" * 80), final(n, 1, "a" * 100)]
    rows.append(user(7, "current"))
    full = service.build_history(rows)
    assert len(full) == 13 and not str(full[0]["content"]).startswith(service.OMITTED_MARK)
    h = service.build_history(rows, context_chars=500)
    assert_valid_anthropic_messages(h)
    assert h[0]["content"].startswith(service.OMITTED_MARK + "\n\n")
    assert h[-1] == {"role": "user", "content": "current"}
    assert len(h) < len(full)
    assert "question 1 " not in json.dumps(h) and "question 6 " in json.dumps(h)
    # even a tiny budget keeps the current turn
    tiny = service.build_history(rows, context_chars=1)
    assert [m["content"] for m in tiny] == [f"{service.OMITTED_MARK}\n\ncurrent"]


def test_history_makes_tool_use_ids_unique():
    rows = [user(1, "q"), *tool_step(1, 1, "dup", out="first"), *tool_step(1, 2, "dup", out="second"),
            row(1, "tool_use", 3, "{}", "get_task", ""), row(1, "tool_result", 3, "third", "get_task", ""),
            final(1, 4, "end"), user(2, "n")]
    h = service.build_history(rows)
    assert_valid_anthropic_messages(h)  # fails on duplicate or empty ids
    out = [b["content"] for m in h if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_result"]
    assert out == ["first", "second", "third"]


def test_history_without_rows():
    assert service.build_history([]) == []
    assert service.build_history([], "hi") == [{"role": "user", "content": "hi"}]


def test_history_survives_a_turn_without_its_user_row():
    h = service.build_history([final(1, 1, "orphan answer"), user(2, "q")])
    assert_valid_anthropic_messages(h)
    assert h[0]["content"] == "(message unavailable)"


# ------------------------------------------------------------------ title rule
@pytest.mark.parametrize("text,title", [
    ("Summarize what happened", "Summarize what happened"),
    ("\n\n  first real line  \nsecond line", "first real line"),
    ("x" * 40, "x" * 40),
    ("y" * 41, "y" * 37 + "..."),
    ("z" * 500, "z" * 37 + "..."),
    ("   \n  ", ""),
    ("Why did @[finding#4 SQL injection] fail?", "Why did @SQL injection fail?"),
    ("@[goal#12] status", "@goal#12 status"),
])
def test_title_rule(text, title):
    assert service.title_from(text) == title
    assert len(service.title_from(text)) <= 40


def test_summary_helpers():
    assert service.first_line("\n  a b \nc") == "a b"
    assert service.first_line("x" * 300) == "x" * 200
    assert service.clean("a\x00b") == "ab"
    assert service.clean("x\ud800y") == "x?y"  # lone surrogates cannot be stored
    assert service.clean(None) == ""


# ------------------------------------------------------------------ database: sessions
async def test_seq_is_unique_and_gap_free_under_concurrency(pool):
    tid = await make_task(pool)
    created = await asyncio.gather(*[service.create_session(pool, tid) for _ in range(12)])
    assert sorted(s["seq"] for s in created) == list(range(1, 13))
    assert len({s["id"] for s in created}) == 12
    other = await make_task(pool)
    assert (await service.create_session(pool, other, "  named  "))["seq"] == 1  # seq is per task
    s = await service.create_session(pool, other)
    assert s["seq"] == 2 and s["title"] == ""
    assert (await service.get_session(pool, other, 0 + int(s["id"])))["title"] == ""


async def test_session_dto_shape_and_listing(pool):
    tid = await make_task(pool)
    a = await service.create_session(pool, tid, "first")
    b = await service.create_session(pool, tid)
    assert set(a) == {"id", "task_id", "seq", "title", "created_at", "updated_at", "messages", "turns",
                      "input_tokens", "output_tokens", "running"}
    assert isinstance(a["id"], str) and a["task_id"] == str(tid) and a["title"] == "first"
    assert (a["messages"], a["turns"], a["input_tokens"], a["output_tokens"], a["running"]) == (0, 0, 0, 0, False)
    sid = int(a["id"])
    await service.add_user_message(pool, tid, sid, "q1", "q1")
    await service.add_message(pool, sid, tid, 1, "result", summary="completed", input_tokens=70, output_tokens=7)
    await service.add_user_message(pool, tid, sid, "q2", "q2")
    await service.add_message(pool, sid, tid, 2, "result", summary="completed", input_tokens=30, output_tokens=3)
    listing = await service.list_sessions(pool, tid, running_id=sid)
    assert [s["id"] for s in listing["sessions"]] == [b["id"], a["id"]]  # newest first
    assert listing["current"] == b["id"]
    first = listing["sessions"][1]
    assert (first["messages"], first["turns"], first["input_tokens"], first["output_tokens"]) == (4, 2, 100, 10)
    assert first["running"] is True and listing["sessions"][0]["running"] is False
    assert listing["totals"] == {"input_tokens": 100, "output_tokens": 10}
    empty = await service.list_sessions(pool, await make_task(pool))
    assert empty == {"sessions": [], "current": None, "totals": {"input_tokens": 0, "output_tokens": 0}}


async def test_rename_and_delete_session(pool):
    tid = await make_task(pool)
    s = await service.create_session(pool, tid, "old")
    sid = int(s["id"])
    r = await service.rename_session(pool, tid, sid, "  New name  ")
    assert r["title"] == "New name"
    for bad in ("", "   ", "t" * 121):
        with pytest.raises(service.ChatError) as e:
            await service.rename_session(pool, tid, sid, bad)
        assert e.value.status_code == 400
    assert (await service.rename_session(pool, tid, sid, "t" * 120))["title"] == "t" * 120
    await service.add_user_message(pool, tid, sid, "hello", "hello")
    with pytest.raises(service.ChatError) as e:
        await service.delete_session(pool, tid, sid, running_id=sid)
    assert e.value.status_code == 409
    await service.delete_session(pool, tid, sid)
    assert await pool.fetchval("SELECT count(*) FROM chat_messages WHERE session_id=$1", sid) == 0  # cascade
    with pytest.raises(service.ChatError) as e:
        await service.get_session(pool, tid, sid)
    assert e.value.status_code == 404


async def test_user_message_sets_title_once(pool):
    tid = await make_task(pool)
    sid = int((await service.create_session(pool, tid))["id"])
    mid, turn = await service.add_user_message(pool, tid, sid, "First question about findings\nmore", "x")
    assert turn == 1
    assert (await service.get_session(pool, tid, sid))["title"] == "First question about findings"
    mid2, turn2 = await service.add_user_message(pool, tid, sid, "Another one", "Another one")
    assert turn2 == 2 and mid2 > mid
    assert (await service.get_session(pool, tid, sid))["title"] == "First question about findings"
    m = await service.get_message(pool, tid, sid, mid)
    assert m["kind"] == "user" and m["summary"] == "First question about findings"
    assert m["detail"] == "First question about findings\nmore" and m["metadata"] is None and m["step"] is None
    # a named session keeps its name
    named = int((await service.create_session(pool, tid, "Mine"))["id"])
    await service.add_user_message(pool, tid, named, "whatever", "whatever")
    assert (await service.get_session(pool, tid, named))["title"] == "Mine"


async def test_user_message_metadata_and_nul_safety(pool):
    tid = await make_task(pool)
    sid = int((await service.create_session(pool, tid))["id"])
    mentions = [{"kind": "goal", "id": "3", "label": "Find the banner"}]
    mid, _ = await service.add_user_message(pool, tid, sid, "see @[goal#3 Find the banner]\x00", "expanded\x00 text",
                                            mentions)
    m = await service.get_message(pool, tid, sid, mid)
    assert m["metadata"] == {"llm_text": "expanded text", "mentions": mentions}
    assert "\x00" not in m["detail"]


# ------------------------------------------------------------------ database: messages
async def _fill(pool, n=25):
    tid = await make_task(pool)
    sid = int((await service.create_session(pool, tid))["id"])
    ids = [await service.add_message(pool, sid, tid, 1, "text", step=1, detail=f"m{i}") for i in range(n)]
    return tid, sid, ids


async def test_message_pagination_semantics(pool):
    tid, sid, ids = await _fill(pool)
    got = lambda page: [int(m["id"]) for m in page["messages"]]

    latest = await service.list_messages(pool, tid, sid, limit=10)
    assert got(latest) == ids[-10:] and latest["has_more"] is True and latest["last_id"] == str(ids[-1])
    everything = await service.list_messages(pool, tid, sid)  # default: latest 200
    assert got(everything) == ids and everything["has_more"] is False

    older = await service.list_messages(pool, tid, sid, before_id=ids[10], limit=5)
    assert got(older) == ids[5:10] and older["has_more"] is True and older["last_id"] == str(ids[9])
    oldest = await service.list_messages(pool, tid, sid, before_id=ids[5], limit=10)
    assert got(oldest) == ids[:5] and oldest["has_more"] is False
    assert (await service.list_messages(pool, tid, sid, before_id=ids[0]))["messages"] == []

    page = await service.list_messages(pool, tid, sid, after_id=0, limit=10)
    assert got(page) == ids[:10] and page["has_more"] is True and page["last_id"] == str(ids[9])
    rest = await service.list_messages(pool, tid, sid, after_id=ids[9], limit=100)
    assert got(rest) == ids[10:] and rest["has_more"] is False and rest["last_id"] == str(ids[-1])
    exact = await service.list_messages(pool, tid, sid, after_id=ids[14], limit=10)  # exactly 10 left
    assert got(exact) == ids[15:] and exact["has_more"] is False
    none = await service.list_messages(pool, tid, sid, after_id=ids[-1])
    assert none == {"messages": [], "has_more": False, "last_id": str(ids[-1])}

    with pytest.raises(service.ChatError) as e:
        await service.list_messages(pool, tid, sid, after_id=1, before_id=2)
    assert e.value.status_code == 400
    empty_sid = int((await service.create_session(pool, tid))["id"])
    assert await service.list_messages(pool, tid, empty_sid) == {"messages": [], "has_more": False, "last_id": "0"}


async def test_detail_truncation_flag_and_full_fetch(pool):
    tid = await make_task(pool)
    sid = int((await service.create_session(pool, tid))["id"])
    big, cap = "b" * 9000, service.DETAIL_CAP
    ids = {}
    for kind in ("user", "text", "thinking", "tool_use", "tool_result", "error"):
        ids[kind] = await service.add_message(pool, sid, tid, 1, kind, step=1, detail=big)
    ids["exact"] = await service.add_message(pool, sid, tid, 1, "tool_result", step=1, detail="e" * cap)
    page = await service.list_messages(pool, tid, sid)
    by_id = {int(m["id"]): m for m in page["messages"]}
    for kind in ("thinking", "tool_use", "tool_result"):
        m = by_id[ids[kind]]
        assert m["detail_truncated"] is True and len(m["detail"]) == cap
    for kind in ("user", "text", "error"):
        m = by_id[ids[kind]]
        assert m["detail_truncated"] is False and len(m["detail"]) == 9000
    assert by_id[ids["exact"]]["detail_truncated"] is False and len(by_id[ids["exact"]]["detail"]) == cap
    full = await service.get_message(pool, tid, sid, ids["tool_result"])
    assert full["detail_truncated"] is False and full["detail"] == big
    assert set(full) == {"id", "session_id", "turn", "step", "kind", "tool_name", "tool_use_id", "is_error", "summary",
                         "detail", "detail_truncated", "metadata", "input_tokens", "output_tokens", "created_at"}
    with pytest.raises(service.ChatError) as e:
        await service.get_message(pool, tid, sid, 987654321)
    assert e.value.status_code == 404


async def test_session_of_another_task_is_not_found(pool):
    t1, t2 = await make_task(pool), await make_task(pool)
    sid = int((await service.create_session(pool, t1))["id"])
    for call in (service.get_session(pool, t2, sid), service.list_messages(pool, t2, sid),
                 service.rename_session(pool, t2, sid, "x"), service.delete_session(pool, t2, sid)):
        with pytest.raises(service.ChatError) as e:
            await call
        assert e.value.status_code == 404 and e.value.message == "chat session not found"
    with pytest.raises(service.ChatError) as e:
        await service.ensure_task(pool, 987654321)
    assert (e.value.status_code, e.value.message) == (404, "task not found")
