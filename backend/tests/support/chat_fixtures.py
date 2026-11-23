"""Fixtures and fakes shared by the chat tests. Import what you need into the test module, e.g.

    from support.chat_fixtures import chat_tools, client, fake_llm, pool  # noqa: F401  (pytest fixtures)

Every fake `llm.call` validates its `messages` with `assert_valid_anthropic_messages` before answering.
"""
from __future__ import annotations

import asyncio
import copy
import inspect
import sys
import time
import types
from dataclasses import dataclass
from typing import Any

import asyncpg
import httpx
import pytest

from app.chat import manager
from app.db import pool as dbpool
from app.main import app
from app.runner import llm
from support.llm_validate import assert_valid_anthropic_messages


# ------------------------------------------------------------------ building model responses
def text(s: str) -> dict:
    return {"type": "text", "text": s}


def thinking(s: str, signature: str = "sig-1") -> dict:
    return {"type": "thinking", "thinking": s, "signature": signature}


def use(tid: str | None, name: str, **args: Any) -> dict:
    b: dict[str, Any] = {"type": "tool_use", "name": name, "input": args}
    if tid is not None:
        b["id"] = tid
    return b


def resp(*blocks: dict, usage: tuple[int, int] = (10, 5), stop: str | None = None) -> dict:
    out: dict[str, Any] = {"content": list(blocks), "usage": {"input_tokens": usage[0], "output_tokens": usage[1]}}
    if stop:
        out["stop_reason"] = stop
    return out


class FakeLLM:
    """Scripted stand-in for `app.runner.llm.call`.

    `steps` items: a response dict, an Exception instance (raised), or a callable `(fake, messages) -> dict`
    (may be async, may block on an event). Every request is validated and recorded (deep-copied).
    """

    def __init__(self, steps: list[Any] | None = None):
        self.steps = list(steps or [])
        self.calls: list[dict] = []

    async def __call__(self, system: str, messages: list[dict], tools: list[dict], **kw: Any) -> dict:
        assert_valid_anthropic_messages(messages)
        self.calls.append({"system": system, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "kw": kw})
        assert self.steps, "fake LLM script exhausted"
        step = self.steps.pop(0)
        if callable(step):
            step = step(self, messages)
            if inspect.isawaitable(step):
                step = await step
        if isinstance(step, BaseException):
            raise step
        return step


# ------------------------------------------------------------------ stub for Backend-B's app.chat.tools
class StubChatTools:
    """Stands in for `app.chat.tools` (chat_tool_defs / execute_chat_tool). Handlers return the result dict."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, str, dict]] = []
        self.handlers: dict[str, Any] = {}
        self.names = ["get_task", "list_events", "slow"]

    def chat_tool_defs(self) -> list[dict]:
        return [{"name": n, "description": f"stub {n}", "input_schema": {"type": "object", "properties": {}}}
                for n in self.names]

    async def execute_chat_tool(self, pool: Any, task_id: int, name: str, args: dict) -> dict:
        self.calls.append((task_id, name, args))
        h = self.handlers.get(name)
        if h is None:
            return {"ok": True, "output": {"tool": name, "args": args}, "error": None}
        out = h(args)
        if inspect.isawaitable(out):
            out = await out
        return out


# ------------------------------------------------------------------ fixtures
@pytest.fixture
async def pool(dsn, monkeypatch):
    p = await asyncpg.create_pool(dsn, min_size=1, max_size=10)
    monkeypatch.setattr(dbpool, "_pool", p)
    yield p
    await manager.shutdown()  # never leave a turn running into the next test
    await p.close()


@pytest.fixture
async def client(pool):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


@pytest.fixture
def llm_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test-key-1234567890")
    monkeypatch.setenv("LLM_FORMAT", "anthropic")
    monkeypatch.setenv("LLM_MODEL", "test-model-1")
    return "unit-test-key-1234567890"


@pytest.fixture
def fake_llm(monkeypatch, llm_key):
    f = FakeLLM()
    monkeypatch.setattr(llm, "call", f)
    return f


@pytest.fixture
def chat_tools(monkeypatch):
    stub = StubChatTools()
    mod = types.ModuleType("app.chat.tools")
    mod.chat_tool_defs = stub.chat_tool_defs  # type: ignore[attr-defined]
    mod.execute_chat_tool = stub.execute_chat_tool  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.chat.tools", mod)
    return stub


class StubMentionError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class StubExpanded:
    text: str
    refs: list


class StubMentions:
    """Stands in for `app.chat.mentions` (expand_message / MentionError / Expanded)."""

    MentionError = StubMentionError
    Expanded = StubExpanded

    def __init__(self) -> None:
        self.calls: list[tuple[int, str]] = []
        self.result: StubExpanded | None = None
        self.error: Exception | None = None

    async def expand_message(self, pool: Any, task_id: int, message: str) -> StubExpanded:
        self.calls.append((task_id, message))
        if self.error is not None:
            raise self.error
        return self.result or StubExpanded(message, [])


@pytest.fixture
def mentions_stub(monkeypatch):
    stub = StubMentions()
    mod = types.ModuleType("app.chat.mentions")
    mod.expand_message = stub.expand_message  # type: ignore[attr-defined]
    mod.MentionError = StubMentionError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.chat.mentions", mod)
    return stub


# ------------------------------------------------------------------ helpers
async def make_task(pool: Any, name: str = "chat demo") -> int:
    from app.tasks import service as svc
    t = await svc.create_task(pool, name, "", "review me", start=False)  # tracked by conftest, deleted afterwards
    return int(t["id"])


async def rows_of(pool: Any, sid: int | str) -> list[asyncpg.Record]:
    return await pool.fetch("SELECT * FROM chat_messages WHERE session_id = $1 ORDER BY id", int(sid))


async def wait_for(cond: Any, timeout: float = 10.0, what: str = "condition") -> None:
    """Poll a (sync or async) predicate until it is true."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = cond()
        if inspect.isawaitable(v):
            v = await v
        if v:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


@dataclass
class Gate:
    """An asyncio.Event with a `reached` flag, used to hold a fake LLM call or tool call open."""
    release: asyncio.Event
    reached: asyncio.Event

    @classmethod
    def new(cls) -> Gate:
        return cls(asyncio.Event(), asyncio.Event())

    async def hold(self) -> None:
        self.reached.set()
        await self.release.wait()


def blocked(gate: Gate, response: Any) -> Any:
    """A FakeLLM step that holds the call open until `gate.release` is set, then answers `response`."""
    async def step(fake: FakeLLM, messages: list[dict]) -> Any:
        await gate.hold()
        return response
    return step
