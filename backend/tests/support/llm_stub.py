"""A tiny local HTTP server that speaks the Anthropic Messages or the OpenAI chat-completions wire format.

It lets tests run the REAL `app.runner.llm.call` adapter and check what the chat engine actually sends:
every request body is validated, recorded in `.requests`, and answered from a script. Validation problems are
collected in `.errors` (and answered with HTTP 400) so a test can assert there were none.

Script items: ("text", "answer"), ("tool", "text before", "tool_name", {args}), ("http_error", status, "body").
Ports 8069 down to 8061 are tried (the range reserved for the builders of this feature).
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from support.llm_validate import assert_valid_anthropic_messages

PORTS = range(8069, 8060, -1)  # from the top of the range down, so builders who start low do not collide


def _validate_openai(messages: list[dict]) -> None:
    assert messages and messages[0]["role"] == "system" and messages[0]["content"], "first message must be the system prompt"
    body = messages[1:]
    assert body and body[0]["role"] == "user", "the conversation must start with a user message"
    assert body[-1]["role"] in ("user", "tool"), "the last message must be answered by the model"
    i = 0
    while i < len(body):
        m = body[i]
        if m["role"] == "assistant" and m.get("tool_calls"):
            ids = [c["id"] for c in m["tool_calls"]]
            assert len(set(ids)) == len(ids), "duplicate tool_call ids"
            got = [t.get("tool_call_id") for t in body[i + 1:i + 1 + len(ids)]]
            assert [t["role"] for t in body[i + 1:i + 1 + len(ids)]] == ["tool"] * len(ids), "tool results must follow"
            assert got == ids, f"tool results {got} do not match tool calls {ids}"
            assert all(isinstance(t["content"], str) and t["content"] for t in body[i + 1:i + 1 + len(ids)])
            i += 1 + len(ids)
            continue
        assert m["role"] in ("user", "assistant"), f"unexpected role {m['role']!r} at {i}"
        assert m["content"], f"empty content at {i}"
        i += 1


class StubLLMServer:
    def __init__(self, fmt: str, key: str, script: list[tuple]):
        self.fmt, self.key, self.script = fmt, key, list(script)
        self.requests: list[dict] = []
        self.errors: list[str] = []
        self._http: ThreadingHTTPServer | None = None
        self.port = 0

    # -- wire formats
    def _reply(self, item: tuple) -> dict:
        usage = {"input_tokens": 11, "output_tokens": 3}
        if item[0] == "text":
            if self.fmt == "anthropic":
                return {"id": "msg_1", "type": "message", "role": "assistant", "stop_reason": "end_turn", "usage": usage,
                        "content": [{"type": "text", "text": item[1]}]}
            return {"choices": [{"message": {"role": "assistant", "content": item[1]}}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 3}}
        _, text, name, args = item
        n = len(self.requests)
        if self.fmt == "anthropic":
            content: list[dict] = [{"type": "text", "text": text}] if text else []
            content.append({"type": "tool_use", "id": f"toolu_stub{n}", "name": name, "input": args})
            return {"id": "msg_1", "type": "message", "role": "assistant", "stop_reason": "tool_use", "usage": usage,
                    "content": content}
        call = {"id": f"call_stub{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        return {"choices": [{"message": {"role": "assistant", "content": text or None, "tool_calls": [call]}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3}}

    def _check(self, path: str, headers: Any, body: dict) -> None:
        if self.fmt == "anthropic":
            assert path == "/v1/messages", path
            assert headers.get("x-api-key") == self.key and headers.get("anthropic-version")
            assert isinstance(body["system"], str) and body["system"].strip()
            assert isinstance(body["max_tokens"], int) and body["max_tokens"] > 0
            assert body["model"] == "stub-model"
            assert body["tools"] and all({"name", "description", "input_schema"} <= set(t) for t in body["tools"])
            assert_valid_anthropic_messages(body["messages"])
        else:
            assert path.endswith("/chat/completions"), path
            assert headers.get("Authorization") == f"Bearer {self.key}"
            assert body["model"] == "stub-model" and body["max_tokens"] > 0
            assert body["tools"] and all(t["type"] == "function" for t in body["tools"])
            _validate_openai(body["messages"])

    # -- server plumbing
    def start(self) -> int:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw)
                outer.requests.append(body)
                status, payload = 200, {}
                try:
                    outer._check(self.path, self.headers, body)
                    item = outer.script.pop(0)
                    if item[0] == "http_error":
                        status, payload = item[1], item[2]
                    else:
                        payload = outer._reply(item)
                except Exception as e:  # noqa: BLE001 - reported to the test through .errors
                    outer.errors.append(f"{type(e).__name__}: {e}")
                    status, payload = 400, {"error": str(e)[:200]}
                data = payload if isinstance(payload, str) else json.dumps(payload)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data.encode())))
                self.end_headers()
                self.wfile.write(data.encode())

            def log_message(self, *a: Any) -> None:
                pass

        for port in PORTS:
            try:
                self._http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
                break
            except OSError:
                continue
        if self._http is None:
            raise RuntimeError("no free port in 8061-8069 for the stub LLM server")
        self.port = self._http.server_address[1]
        threading.Thread(target=self._http.serve_forever, daemon=True).start()
        return self.port

    def stop(self) -> None:
        if self._http is not None:
            self._http.shutdown()
            self._http.server_close()
            self._http = None
