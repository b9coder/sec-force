"""Provider resolution and the OpenRouter wire format, against a local fake OpenAI-compatible server."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from secforce_agent.agents.llm import DEFAULT_MODELS, LLMClient, Understanding, resolve_provider
from secforce_shared.core.config import get_settings
from secforce_shared.core.logging import redact

FAKE_KEY = "sk-or-v1-" + "0" * 48


@pytest.fixture
def keys(monkeypatch):
    s = get_settings()

    def set_keys(**kw):
        for name in ("anthropic_api_key", "openai_api_key", "openrouter_api_key"):
            monkeypatch.setattr(s, name, kw.get(name.removesuffix("_api_key")))
        monkeypatch.setattr(s, "llm_provider", kw.get("provider", "auto"))
        monkeypatch.setattr(s, "llm_model", kw.get("model"))
        # a locally configured OpenRouter model would otherwise replace the default these tests check
        monkeypatch.setattr(s, "openrouter_model", kw.get("openrouter_model"))
        return s

    return set_keys


def test_auto_picks_openrouter_when_it_is_the_only_key(keys):
    keys(openrouter=FAKE_KEY)
    assert resolve_provider() == ("openrouter", DEFAULT_MODELS["openrouter"])


def test_auto_prefers_direct_provider_keys(keys):
    keys(openrouter=FAKE_KEY, anthropic="sk-ant-x")
    assert resolve_provider()[0] == "anthropic"


def test_explicit_openrouter_without_key_falls_back_to_mock(keys):
    keys(provider="openrouter")
    assert resolve_provider() == ("mock", DEFAULT_MODELS["mock"])


def test_model_override_and_settings_choice(keys):
    keys(openrouter=FAKE_KEY, anthropic="sk-ant-x", model="openai/gpt-4.1")
    assert resolve_provider({"provider": "openrouter"}) == ("openrouter", "openai/gpt-4.1")
    assert resolve_provider({"provider": "openrouter", "model": "anthropic/claude-sonnet-4.6"})[1] == "anthropic/claude-sonnet-4.6"


def test_openrouter_keys_are_redacted_in_logs():
    assert FAKE_KEY not in redact(f"calling with {FAKE_KEY}")
    assert "abcdef" not in redact("Authorization: Bearer abcdefabcdefabcdefabcdef")


class _FakeOpenRouter(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def log_message(self, *a):  # keep test output quiet
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeOpenRouter.requests.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                         "title": self.headers.get("X-Title"), "body": body})
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for word in ("Critical ", "findings ", "rose."):
                chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
                         "choices": [{"index": 0, "delta": {"content": word}, "finish_reason": None}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        tool = body["tools"][0]["function"]["name"]
        args = {"intent": "question", "domains": ["vulnerability"], "entity_terms": ["asset"],
                "capability_ids": ["VM-001"], "reasoning": "asks about vulnerability exposure"}
        resp = {"id": "r1", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{"id": "t1", "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}]}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def fake_openrouter(keys, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _FakeOpenRouter)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s = keys(openrouter=FAKE_KEY, provider="openrouter")
    monkeypatch.setattr(s, "openrouter_base_url", f"http://127.0.0.1:{server.server_port}/api/v1")
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    _FakeOpenRouter.requests = []
    yield _FakeOpenRouter.requests
    server.shutdown()


def test_openrouter_structured_output_uses_tool_calling(fake_openrouter):
    llm = LLMClient()
    assert llm.describe() == {"provider": "openrouter", "model": DEFAULT_MODELS["openrouter"], "live": True}
    out = llm.understand("Which assets carry the most critical vulnerabilities?",
                         [{"key": "vulnerability", "name": "Vulnerability"}],
                         [{"id": "VM-001", "domain": "vulnerability", "name": "Exposure", "description": "x"}],
                         [{"name": "Asset", "domain": "vulnerability"}])
    assert isinstance(out, Understanding) and out.capability_ids == ["VM-001"]
    req = fake_openrouter[0]
    assert req["path"] == "/api/v1/chat/completions"
    assert req["auth"] == f"Bearer {FAKE_KEY}" and req["title"] == "SecForce"
    assert req["body"]["model"] == DEFAULT_MODELS["openrouter"]
    assert req["body"]["tools"][0]["function"]["name"] == "Understanding"
    props = req["body"]["tools"][0]["function"]["parameters"]["properties"]
    assert {"capability_picks", "catalog_fit", "missing_capability"} <= set(props) and "capability_ids" not in props
    assert "response_format" not in req["body"]


def test_openrouter_streams_narrative(fake_openrouter):
    text = "".join(LLMClient().stream_narrative("q", [{"title": "t", "summary": "s", "classification": "confirmed_signal"}], "question"))
    assert "Critical findings rose." in text
