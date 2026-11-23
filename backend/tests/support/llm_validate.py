"""Strict structural validator for Anthropic-style `messages` lists.

Every fake `llm.call` in the chat tests runs its `messages` argument through
`assert_valid_anthropic_messages`, so a regression in history rebuilding fails loudly
instead of only being rejected by a real provider.

Rules (all enforced):
  * the list is non-empty, the first message is `user`, roles strictly alternate, and the last message is `user`
    (the model is always asked to produce the next assistant message);
  * no empty / whitespace-only text (plain string content or `text` blocks), no empty content lists;
  * assistant blocks are `text`, `thinking`, `redacted_thinking` or `tool_use`; user blocks are `text` or `tool_result`;
  * every `tool_use` has a non-empty unique `id` (unique across the whole conversation), a non-empty `name`
    and a dict `input`;
  * every assistant message with `tool_use` blocks is followed by a user message whose leading blocks are
    `tool_result` blocks for exactly those ids (no missing, no extra, no duplicates); only text may follow them;
  * a `tool_result` never appears without its `tool_use` in the immediately preceding assistant message,
    and its `content` is non-empty.
"""
from __future__ import annotations

from typing import Any

_ASSISTANT_BLOCKS = {"text", "thinking", "redacted_thinking", "tool_use"}
_USER_BLOCKS = {"text", "tool_result"}


def _fail(i: int, msg: str) -> None:
    raise AssertionError(f"invalid messages[{i}]: {msg}")


def _check_text(i: int, text: Any) -> None:
    if not isinstance(text, str) or not text.strip():
        _fail(i, f"empty or non-string text {text!r}")


def _blocks(i: int, m: dict) -> list[dict]:
    c = m.get("content")
    if isinstance(c, str):
        _check_text(i, c)
        return [{"type": "text", "text": c}]
    if not isinstance(c, list) or not c:
        _fail(i, f"content must be a non-empty string or list, got {c!r}")
    for b in c:
        if not isinstance(b, dict) or "type" not in b:
            _fail(i, f"block without a type: {b!r}")
    return c


def assert_valid_anthropic_messages(messages: list[dict]) -> None:
    assert isinstance(messages, list) and messages, "messages must be a non-empty list"
    seen_ids: set[str] = set()
    pending: list[str] | None = None  # tool_use ids the next user message must answer
    prev_role = None
    for i, m in enumerate(messages):
        assert isinstance(m, dict), f"messages[{i}] is not a dict"
        role = m.get("role")
        if role not in ("user", "assistant"):
            _fail(i, f"unknown role {role!r}")
        if i == 0 and role != "user":
            _fail(i, "first message must be a user message")
        if role == prev_role:
            _fail(i, f"role {role!r} repeats; roles must alternate")
        blocks = _blocks(i, m)
        allowed = _ASSISTANT_BLOCKS if role == "assistant" else _USER_BLOCKS
        for b in blocks:
            if b["type"] not in allowed:
                _fail(i, f"block type {b['type']!r} not allowed in a {role} message")
            if b["type"] == "text":
                _check_text(i, b.get("text"))

        if role == "assistant":
            if pending:
                _fail(i, f"tool_use ids {pending} were not answered by a user message")
            uses = [b for b in blocks if b["type"] == "tool_use"]
            for b in uses:
                tid = b.get("id")
                if not isinstance(tid, str) or not tid:
                    _fail(i, f"tool_use without an id: {b!r}")
                if tid in seen_ids:
                    _fail(i, f"duplicate tool_use id {tid!r}")
                seen_ids.add(tid)
                if not isinstance(b.get("name"), str) or not b["name"]:
                    _fail(i, f"tool_use {tid!r} without a name")
                if not isinstance(b.get("input"), dict):
                    _fail(i, f"tool_use {tid!r} input must be a dict")
            pending = [b["id"] for b in uses]
        else:
            results = [b for b in blocks if b["type"] == "tool_result"]
            # tool_result blocks must be the leading run of the message
            lead = 0
            while lead < len(blocks) and blocks[lead]["type"] == "tool_result":
                lead += 1
            if lead != len(results):
                _fail(i, "tool_result blocks must come before any text block")
            got = [b.get("tool_use_id") for b in results]
            if sorted(map(str, got)) != sorted(pending or []):
                _fail(i, f"tool_result ids {got} do not match the preceding tool_use ids {pending or []}")
            for b in results:
                c = b.get("content")
                if isinstance(c, str):
                    _check_text(i, c)
                elif not (isinstance(c, list) and c):
                    _fail(i, f"tool_result {b.get('tool_use_id')!r} has empty content")
                if "is_error" in b and not isinstance(b["is_error"], bool):
                    _fail(i, "is_error must be a bool")
            pending = None
        prev_role = role
    assert prev_role == "user", "the last message must be a user message (the model is asked to answer it)"
    assert not pending, f"unanswered tool_use ids {pending}"
