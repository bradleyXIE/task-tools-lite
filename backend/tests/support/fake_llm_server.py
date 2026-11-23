"""The real API with a deterministic, scripted "LLM": for exercising the review chat without a provider.

Importing this module sets LLM_API_KEY=fake-key and LLM_FORMAT=anthropic (so the chat is "available"), replaces
`app.runner.llm.call` with the scripted brain below, and exposes the unchanged `app.main:app` as `app`.

Run it from `backend/` against the ISOLATED test database (it refuses to start unless the database name of
DATABASE_URL ends with "_test"; never use the development database), with the same DATA_DIR as the
seed script (both default to <repo>/data/demo, which never collides with the real `<repo>/data/tasks/*`):

    DATABASE_URL=postgresql://<user>:<password>@127.0.0.1:5440/tasktools_test \\
    .venv/bin/python tests/support/seed_demo.py            # prints the demo task id
    DATABASE_URL=postgresql://<user>:<password>@127.0.0.1:5440/tasktools_test \\
    .venv/bin/uvicorn --app-dir tests/support fake_llm_server:app --port 8061

(ports 8060-8069 are for test servers; point a web dev server at it with API_URL=http://127.0.0.1:8061).

The brain looks at the LAST text the user typed (the appended @-mention snapshot is ignored) and answers:

    contains "summar"          step 1: a thinking block (fake signature), text, and graph_overview + list_findings +
                               list_runs tool calls; step 2: a Markdown answer (headings, table, lists) that cites the
                               real ids found in the tool results
    contains "event", or an    step 1: get_event for the mentioned id (without a mention: list_events with
    @[event#id ...] token      only_failed, then get_event for the first row); then a Markdown answer
    contains "slow"            sleeps 30 s before answering (use it to test Stop)
    contains "fail"            raises LLMError("simulated provider failure") (an error row in the chat); the exact quick
                               prompt "Why did it fail or stall?" is answered as a retrospective instead
    contains "hint"            add_task_hint with the text after "hint" (or a default), then a confirmation; when
                               control tools are disabled it explains that it cannot
    anything else              a short plain answer
    (checked in that order)

Side questions (/btw): a call whose system prompt contains "side-channel assistant" is answered by a separate tiny brain
(it never looks at the intents above): a short Markdown reply that quotes the question and one real fact read from the
context (the most severe finding, else the task status). A question containing "slow" sleeps 30 s first (to test Cancel),
one containing "fail" raises LLMError("simulated provider failure"). Only the question counts, never the context.

Every reply carries a realistic `usage`. Every message list of a chat call is checked with
tests/support/llm_validate.py (when present); a violation becomes an LLMError, so a history bug is visible in the chat.
Calls of the task runner (system prompt starting "You are an autonomous task agent") block forever, so tasks that are
"running" in the test database stay running instead of being driven by the fake brain.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlsplit

if not urlsplit(os.environ.get("DATABASE_URL", "")).path.lstrip("/").endswith("_test"):
    raise RuntimeError("fake_llm_server: refusing to start: DATABASE_URL must name a database whose name ends with _test "
                       "(this server lets a scripted brain read and change tasks)")
os.environ["LLM_API_KEY"] = "fake-key"
os.environ["LLM_FORMAT"] = "anthropic"
os.environ.setdefault("LLM_MODEL", "fake-review-brain")
os.environ.setdefault("DATA_DIR", str(Path(__file__).resolve().parents[3] / "data" / "demo"))

from app.runner import llm as _llm  # imported after the environment is set
from app.runner.llm import LLMError

RUNNER_MARKER = "You are an autonomous task agent"
SIDE_MARKER = "side-channel assistant"
SNAPSHOT_MARK = "\n\n[Snapshot of records referenced by the user]"
QUICK_RETRO = "why did it fail or stall?"
EVENT_TOKEN = re.compile(r"@\[event#([0-9]{1,18})(?: [^\]\r\n]*)?\]")
_RUN = secrets.token_hex(3)
_counter = 0


def _load_validator():
    path = Path(__file__).with_name("llm_validate.py")
    if not path.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location("fake_llm_validate", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.assert_valid_anthropic_messages
    except Exception:  # noqa: BLE001 - the validator is optional
        return None


_validate = _load_validator()


def _next_id(prefix: str) -> str:
    global _counter
    _counter += 1
    return f"{prefix}_{_RUN}_{_counter:04d}"


# ------------------------------------------------------------------ reading the conversation
def _blocks(content) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)]


def _text_of(content) -> str:
    return "\n".join(b.get("text", "") for b in _blocks(content) if b.get("type") == "text")


def _result_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c
    return "\n".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else ""


def _parse(text: str):
    try:
        v = json.loads(text)
    except ValueError:
        return text
    if isinstance(v, dict) and set(v) == {"ok", "output", "error"}:
        return v["output"]  # tolerate the {ok, output, error} wrapper of execute_chat_tool
    return v


def _read(messages: list[dict]) -> tuple[str, list[dict]]:
    """(what the user typed last, the tool results that came after it as [{name, value, error, text}])."""
    idx = next((i for i in range(len(messages) - 1, -1, -1)
                if messages[i]["role"] == "user" and _text_of(messages[i]["content"]).strip()), None)
    if idx is None:
        return "", []
    typed = _text_of(messages[idx]["content"]).split(SNAPSHOT_MARK)[0]
    names: dict[str, str] = {}
    results: list[dict] = []
    for m in messages[idx + 1:]:
        for b in _blocks(m["content"]):
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
            elif b.get("type") == "tool_result":
                text = _result_text(b)
                is_error = bool(b.get("is_error"))
                results.append({"name": names.get(b.get("tool_use_id"), "?"), "text": text, "error": is_error,
                                "value": text if is_error else _parse(text)})
    return typed, results


def _first(results: list[dict], name: str):
    return next((r["value"] for r in results if r["name"] == name and not r["error"]), None)


# ------------------------------------------------------------------ answers
def _md_cell(s) -> str:
    return " ".join(str(s).replace("|", "/").split())


def _summary_answer(results: list[dict], retro: bool) -> str:
    ov, findings, runs = _first(results, "graph_overview"), _first(results, "list_findings"), _first(results, "list_runs")
    failed = _first(results, "list_events")
    ov = ov if isinstance(ov, dict) else {}
    runs = runs if isinstance(runs, dict) else {}
    findings = findings if isinstance(findings, list) else []
    task, goals = ov.get("task") or {}, ov.get("goals") or []
    if not (task or findings or runs):
        reasons = "; ".join(f"{r['name']}: {r['text'][:100]}" for r in results if r["error"]) or "no readable result"
        return f"I could not read the task data ({reasons}). Please try again."
    met = sum(1 for g in goals if g.get("met"))
    headline = (f"Task #{task.get('id', '?')} \"{task.get('name') or 'unnamed'}\" is **{task.get('status', 'unknown')}**: "
                f"{met} of {len(goals)} goals met and {len(findings)} findings recorded.")
    out = ["## Outcome", "", headline, ""]
    rows = runs.get("runs") or []
    if rows:
        out += ["## Timeline", "", "| Run | Steps | Tool calls | Errors | Tokens in / out |", "| --- | ---: | ---: | ---: | --- |"]
        for r in rows:
            out.append(f"| {r.get('label', 'Run')} | {r.get('steps', 0)} | {r.get('tool_calls', 0)} | {r.get('errors', 0)} | "
                       f"{r.get('input_tokens', 0)} / {r.get('output_tokens', 0)} |")
        out.append("")
    if goals:
        out += ["## Goals", ""]
        out += [f"- Goal #{g.get('id')} ({'met' if g.get('met') else 'unmet'}): {_md_cell(g.get('text', ''))}" for g in goals]
        out.append("")
    if findings:
        out += ["## Findings", ""]
        out += [f"- Finding #{f.get('id')} [{str(f.get('severity', '')).upper()}] {_md_cell(f.get('name') or f.get('vulnclass', ''))}"
                for f in findings]
        out.append("")
    errors = (runs.get("totals") or {}).get("errors", 0)
    out += ["## What failed or wasted effort", ""]
    bad = (failed or {}).get("events") if isinstance(failed, dict) else None
    if bad:
        out += [f"- Event #{e['id']} (run {e.get('run_no')}, step {e.get('step')}): {_md_cell(e.get('summary', ''))}" for e in bad]
    else:
        out.append(f"- {errors} failed tool call(s) were recorded." if errors else "- No failed tool calls were recorded.")
    out += ["", "## Recommendations", "",
            "1. Check that the tools a plan relies on exist before building on them.",
            "2. Prove the unmet goals first, or state clearly why they cannot be met.",
            "3. Ask me about any event or finding above for the evidence."]
    return "\n".join(out)


def _event_answer(ev: dict) -> str:
    def dump(v, n: int) -> str:
        s = json.dumps(v, ensure_ascii=False)
        return s if len(s) <= n else s[:n] + " ..."

    out = [f"## Event #{ev.get('id')}", "", f"- Tool: `{ev.get('tool_name') or ev.get('kind')}`",
           f"- Position: run {ev.get('run_no')}, step {ev.get('step')}",
           f"- Result: **{'ok' if ev.get('ok') else 'failed'}**", "",
           "**Input**", "", "```json", dump(ev.get("input"), 400), "```", "",
           "**Output**", "", "```json", dump(ev.get("output"), 600), "```"]
    if ev.get("step_context"):
        out += ["", f"The agent wrote at that step: \"{' '.join(str(ev['step_context']).split())[:200]}\""]
    if ev.get("truncated"):
        out += ["", "_The record was truncated; ask for a narrower view if you need the rest._"]
    return "\n".join(out)


# ------------------------------------------------------------------ side questions (/btw)
_TASK_LINE = re.compile(r"^Task #(\d+): (.+)$", re.MULTILINE)
_STATUS_LINE = re.compile(r"^Status: (\w+)", re.MULTILINE)
_GOALS_LINE = re.compile(r"^Goals met: (\d+) of (\d+)", re.MULTILINE)
_FINDING_LINE = re.compile(r"^- #(\d+) \[(critical|high|medium|low|info)\] (.+)$", re.MULTILINE)


def _side_parts(text: str) -> tuple[str, str]:
    """(context, question typed by the user) of a side-question message; the mention snapshot is not the question."""
    end = text.find("</context>")
    context, tail = (text[:end], text[end + len("</context>"):]) if end >= 0 else ("", text)
    _, sep, question = tail.partition("\n\nQuestion: ")
    return context, (question if sep else tail).split(SNAPSHOT_MARK)[0].strip()


def _side_answer(question: str, context: str) -> str:
    """A short Markdown reply: the question quoted plus one real fact from the digest."""
    finding, task = _FINDING_LINE.search(context), _TASK_LINE.search(context)
    status, goals = _STATUS_LINE.search(context), _GOALS_LINE.search(context)
    if finding:
        fact = f"finding #{finding.group(1)} is rated {finding.group(2).upper()}: {finding.group(3)[:100]}"
    elif task and status:
        met = f", {goals.group(1)} of {goals.group(2)} goals met" if goals else ""
        fact = f"task #{task.group(1)} \"{task.group(2)[:60]}\" is **{status.group(1)}**{met}"
    else:
        fact = "the context holds no task data"
    return "\n".join(["**Side answer** (scripted brain, no real model is running)", "",
                      f"> {' '.join(question.split())[:120]}", "", f"From the context: {fact}."])


async def _side_call(system: str, messages: list[dict]) -> dict:
    text = _text_of(messages[-1]["content"])
    context, question = _side_parts(text)
    low = question.lower()
    if "slow" in low:
        await asyncio.sleep(30)  # use it to test Cancel
    elif "fail" in low:
        raise LLMError("simulated provider failure")
    answer = _side_answer(question, context)
    return {"id": _next_id("msg_fake"), "type": "message", "role": "assistant", "model": os.environ.get("LLM_MODEL", ""),
            "content": [_text(answer)], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": max(1, (len(system) + len(text)) // 4), "output_tokens": max(1, len(answer) // 4)}}


# ------------------------------------------------------------------ the scripted brain
def _intent(typed: str) -> str:
    low = typed.lower()
    if low.strip() == QUICK_RETRO:
        return "retro"
    if "summar" in low:
        return "summary"
    if "event" in low or EVENT_TOKEN.search(typed):
        return "event"
    if "slow" in low:
        return "slow"
    if "fail" in low:
        return "fail"
    if "hint" in low:
        return "hint"
    return "plain"


def _tool_use(name: str, **inp) -> dict:
    return {"type": "tool_use", "id": _next_id("toolu_fake"), "name": name, "input": inp}


def _text(s: str) -> dict:
    return {"type": "text", "text": s}


def _thinking(s: str) -> dict:
    return {"type": "thinking", "thinking": s, "signature": "fake-signature-" + secrets.token_hex(8)}


def _plan(typed: str, results: list[dict], available: set[str]) -> list[dict]:
    """The assistant content blocks for this step."""
    intent = _intent(typed)
    if intent in ("summary", "retro"):
        if not results:
            wanted = ["graph_overview", "list_findings", "list_runs"] + (["list_events"] if intent == "retro" else [])
            uses = [_tool_use(n, **({"only_failed": True, "limit": 10} if n == "list_events" else {}))
                    for n in wanted if n in available]
            if uses:
                return [_thinking("The user wants an overview. I will read the task overview, the findings and the "
                                  "run list before answering."),
                        _text("Let me read the task overview, the findings and the runs."), *uses]
        return [_text(_summary_answer(results, intent == "retro"))]
    if intent == "event":
        token = EVENT_TOKEN.search(typed)
        if not results and token and "get_event" in available:
            return [_text(f"Looking at event #{token.group(1)}."), _tool_use("get_event", id=int(token.group(1)))]
        if not results and not token and {"list_events", "get_event"} <= available:
            return [_text("Looking for failed events first."), _tool_use("list_events", only_failed=True, limit=5)]
        ev, listed = _first(results, "get_event"), _first(results, "list_events")
        if isinstance(ev, dict):
            return [_text(_event_answer(ev))]
        rows = listed.get("events") if isinstance(listed, dict) else None
        if rows and "get_event" in available and not any(r["name"] == "get_event" for r in results):
            return [_text(f"The first failed event is #{rows[0]['id']}; opening it."),
                    _tool_use("get_event", id=rows[0]["id"])]
        err = next((r["text"] for r in results if r["error"]), "")
        return [_text("There is no event to show." + (f" ({err[:120]})" if err else ""))]
    if intent == "hint":
        if "add_task_hint" not in available:
            return [_text("Control tools are disabled on this server, so I cannot add a hint to the task.")]
        if not results:
            m = re.search(r"hint\s*[:\-]?\s*(.+)", typed, re.IGNORECASE | re.DOTALL)
            text = " ".join((m.group(1) if m else "").split())[:300] or "Focus on the unmet goal first."
            return [_text("Adding that hint to the task."), _tool_use("add_task_hint", text=text)]
        value = results[0]["value"]
        if results[0]["error"] or not isinstance(value, dict):
            return [_text(f"I could not add the hint: {results[0]['text'][:200]}")]
        return [_text(f"Done: hint #{value.get('id')} was added to the task: \"{value.get('text')}\". "
                      "The runner reads it on its next step.")]
    if intent == "slow":
        return [_text("That took a while, but here is the slow answer.")]
    shown = " ".join(typed.split())[:80]
    return [_text("This is the scripted review brain (no real model is running). Try: \"Summarize what happened\", a "
                  "message with an @ mention of a tool call, \"add a hint: ...\", \"slow\" (to test Stop) or \"fail\" "
                  f"(to test error rows). You wrote: \"{shown}\".")]


async def call(system: str, messages: list[dict], tools: list[dict], max_tokens: int = 4096, **_kw) -> dict:
    """Stand-in for app.runner.llm.call: same signature, Anthropic-shaped result with usage."""
    if system.startswith(RUNNER_MARKER):
        await asyncio.sleep(3600)  # the fake brain does not drive task runs
    if _validate is not None:
        try:
            _validate(messages)
        except AssertionError as e:
            raise LLMError(f"the strict message validator rejected the history: {e}") from e
    if SIDE_MARKER in system:  # a side question: one plain user message, no tools, answered by its own tiny brain
        return await _side_call(system, messages)
    typed, results = _read(messages)
    intent = _intent(typed)
    if intent == "fail":
        raise LLMError("simulated provider failure")
    if intent == "slow" and not results:
        await asyncio.sleep(30)
    content = _plan(typed, results, {t.get("name") for t in tools})
    in_tokens = max(1, (len(system) + len(json.dumps(messages, default=str))) // 4)
    out_tokens = max(1, len(json.dumps(content, default=str)) // 4)
    return {"id": _next_id("msg_fake"), "type": "message", "role": "assistant", "model": os.environ.get("LLM_MODEL", ""),
            "content": content, "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": in_tokens, "output_tokens": out_tokens}}


_llm.call = call  # before app.main (and the chat manager) are imported

from app.main import app as _asgi

app = _asgi
