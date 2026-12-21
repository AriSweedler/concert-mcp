"""adapters/chat_model_http.py on FakeUrlopen: one chat-completions call, the tool call it carries, the failures.

StubChatServer, a chat-completions server on 127.0.0.1, checks the headers a real socket carries.
"""

from __future__ import annotations

import http.server
import json
import threading
import urllib.error

import pytest

from concert_mcp.adapters.chat_model_http import ChatModelClient
from concert_mcp.result import ProviderError
from fakes import FakeUrlopen

URL = "http://orin:8080/v1/chat/completions"


def answer(message: dict) -> dict:
    return {"choices": [{"message": message}]}


def test_complete_and_first_tool_call() -> None:
    fake = FakeUrlopen({("POST", URL): answer({"content": "a movie"})})
    client = ChatModelClient("http://orin:8080/v1/", "qwen", urlopen=fake)
    assert client.complete("sys", "user", max_tokens=5) == "a movie"
    body = json.loads(fake.requests[-1][3] or b"{}")
    assert (
        body["model"] == "qwen"
        and body["max_tokens"] == 5
        and [m["role"] for m in body["messages"]] == ["system", "user"]
    )
    assert (
        ChatModelClient("http://m", "q", urlopen=FakeUrlopen({("POST", "http://m"): answer({})})).complete("", "u")
        == ""
    )

    called = answer({"content": "", "tool_calls": [{"function": {"name": "movie_add", "arguments": '{"film": "G"}'}}]})
    client = ChatModelClient("http://orin:8080/v1", "qwen", urlopen=FakeUrlopen({("POST", URL): called}))
    assert client.first_tool_call(system="s", user="u", tools=[{"type": "function"}]) == (
        "movie_add",
        {"film": "G"},
        "",
    )
    as_dict = answer({"content": "hm", "tool_calls": [{"function": {"name": "lineup", "arguments": {"artist": "Z"}}}]})
    client = ChatModelClient("http://orin:8080/v1", "qwen", urlopen=FakeUrlopen({("POST", URL): as_dict}))
    assert client.first_tool_call(system="s", user="u", tools=[]) == ("lineup", {"artist": "Z"}, "hm")
    client = ChatModelClient(
        "http://orin:8080/v1", "qwen", urlopen=FakeUrlopen({("POST", URL): answer({"content": "no"})})
    )
    assert client.first_tool_call(system="s", user="u", tools=[]) == (None, {}, "no")


def test_an_unreachable_or_unreadable_model_is_a_provider_error() -> None:
    for entry in (urllib.error.URLError("down"), b"not json"):
        client = ChatModelClient("http://orin:8080/v1", "qwen", urlopen=FakeUrlopen({("POST", URL): entry}))
        with pytest.raises(ProviderError) as ei:
            client.complete("s", "u")
        assert ei.value.provider == "model" and ei.value.reply == "Could not reach the model at http://orin:8080/v1."


def test_the_key_and_the_user_agent_ride_on_the_request() -> None:
    seen: list = []

    def capture(req):
        seen.append(req)
        return answer({"content": "ok"})

    fake = FakeUrlopen({("POST", URL): capture})
    ChatModelClient("http://orin:8080/v1", "qwen", api_key="k", urlopen=fake).complete("s", "u")
    ChatModelClient("http://orin:8080/v1", "qwen", urlopen=fake).complete("s", "u")
    keyed, bare = seen
    assert keyed.get_header("Authorization") == "Bearer k"
    assert bare.get_header("Authorization") is None
    assert all(r.get_header("User-agent").startswith("concert-mcp/") for r in seen)


class StubChatServer:
    """A chat-completions server on 127.0.0.1, like a hosted model's: 401 unless `Authorization: Bearer <key>`.

    Records every request's headers. A context manager; `url` is its /v1 base.
    """

    def __init__(self, key: str) -> None:
        self.key = key
        self.headers: list[dict[str, str]] = []
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                stub.headers.append(dict(self.headers.items()))
                ok = self.headers.get("Authorization") == f"Bearer {stub.key}"
                body = json.dumps(answer({"content": "a movie"}) if ok else {"error": "unauthorized"}).encode()
                self.send_response(200 if ok else 401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a: object) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self) -> StubChatServer:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_a_stub_server_sees_the_bearer_key_and_the_user_agent(monkeypatch) -> None:
    monkeypatch.setenv("NO_PROXY", "*")  # the loopback server, never a proxy
    with StubChatServer("test-key-1") as stub:
        assert ChatModelClient(stub.url, "m", api_key="test-key-1").complete("s", "u") == "a movie"
        with pytest.raises(ProviderError):
            ChatModelClient(stub.url, "m").complete("s", "u")
    keyed, bare = stub.headers
    assert keyed["Authorization"] == "Bearer test-key-1" and "Authorization" not in bare
    assert all(h["User-Agent"].startswith("concert-mcp/") for h in stub.headers)
