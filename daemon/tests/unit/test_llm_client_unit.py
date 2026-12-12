"""Unit tests for llm_client -- the module owning complete(), health_check(),
config.toml service resolution and JSON extraction, over the openai SDK and, for an
anthropic-adapter service, the anthropic SDK (context-interest-questions C17-C19).

Real collaborators throughout, per the constitution: a local HTTP server standing in
for the provider (the one boundary permitted to fake) plays the provider. Each test
writes its services into config.toml under the sealed XDG_CONFIG_HOME (conftest.isolated_xdg_env, autouse) -- no mock of prismis_daemon
internals anywhere in this file.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import logging
import os
import threading
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import (
    patch,
)  # claudex-guard: allow-mock -- httpx2, not prismis_daemon

import anthropic
import httpx2
import openai
import pytest

from conftest import (
    MessagesServer,
    messages_error,
    messages_reply,
    write_anthropic_service,
)
from prismis_daemon import llm_client
from prismis_daemon.circuit_breaker import (
    CircuitState,
    QuotaError,
    get_circuit_breaker,
    reset_circuit_breaker,
)
from prismis_daemon.context_analyzer import ContextAnalyzer
from prismis_daemon.llm_call import call_llm_with_circuit_breaker
from prismis_daemon.llm_client import CompleteResult
from prismis_daemon.observability import get_logger
from prismis_daemon.summarizer import ContentSummarizer

# ---------------------------------------------------------------------------
# config.toml service plumbing -- every test points its own named service at its own
# local stub server, under the sealed XDG_CONFIG_HOME conftest.isolated_xdg_env
# (autouse) already provides.
# ---------------------------------------------------------------------------


def _write_service(
    name: str,
    base_url: str,
    *,
    model: str = "stub-model",
    api_key: str | None = None,
) -> None:
    """Append a [services.<name>] table to the sealed config.toml.

    llm_client.resolve_service() always receives an explicit service name, and
    appending keeps each test's service resolvable without disturbing any other
    test's table already written to the same sealed file. `api_key=None` writes no
    api_key line: the service is keyless.
    """
    cfg_home = Path(os.environ["XDG_CONFIG_HOME"])
    config_path = cfg_home / "prismis" / "config.toml"
    block = f'\n[services.{name}]\nbase_url = "{base_url}/v1"\nmodel = "{model}"\n'
    if api_key is not None:
        block += f'api_key = "{api_key}"\n'
    config_path.write_text(config_path.read_text() + block)


@pytest.fixture(autouse=True)
def _clean_circuit_registry() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


@contextmanager
def _running(handler_cls: type[http.server.BaseHTTPRequestHandler]) -> Generator[str]:
    """Start a local HTTP server for `handler_cls`, yield its base URL, tear it down."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    host, port = server.server_address[0], server.server_address[1]
    assert isinstance(host, str), "loopback bind always yields a str host"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _completion_body(
    content: str,
    *,
    finish_reason: str = "stop",
    usage: dict[str, object] | None = None,
) -> bytes:
    payload = {
        "id": "stub-completion",
        "object": "chat.completion",
        "model": "stub-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage
        or {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
    }
    return json.dumps(payload).encode()


def _content_handler(
    content: str,
    *,
    finish_reason: str = "stop",
    usage: dict[str, object] | None = None,
    requests: list[dict[str, object]] | None = None,
) -> type[http.server.BaseHTTPRequestHandler]:
    """A handler answering every chat-completions POST with a fixed `content` string,
    `finish_reason` (the provider's raw value, e.g. "stop" or "length") and `usage`,
    appending each request body it receives to `requests` when given."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            if not self.path.endswith("/chat/completions"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            if requests is not None:
                requests.append(json.loads(raw))
            body = _completion_body(content, finish_reason=finish_reason, usage=usage)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return _Handler


def test_complete_reuses_one_connection_across_calls() -> None:
    """
    INVARIANT: successive complete() calls to one service share one client and so
               one keep-alive connection, rather than each opening its own
    BREAKS: a client built per call opens a connection and TLS context per call and
            leaves them to the garbage collector; cerebro's 1,812-item re-score ran
            out of file descriptors at call 1,016 ("[Errno 24] Too many open files")
    """
    accepted: list[object] = []

    class _Counting(http.server.ThreadingHTTPServer):
        def get_request(self):  # type: ignore[no-untyped-def]
            request = super().get_request()
            accepted.append(request[1])
            return request

    class _KeepAlive(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = _completion_body("ok")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _Counting(("127.0.0.1", 0), _KeepAlive)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _write_service("reuse-svc", f"http://127.0.0.1:{server.server_address[1]}")
        for _ in range(20):
            assert (
                llm_client.complete(
                    prompt="hi", service="reuse-svc", max_tokens=100
                ).text
                == "ok"
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    assert len(accepted) == 1, f"{len(accepted)} connections for 20 calls"


# ---------------------------------------------------------------------------
# SC-1: complete() returns the result shape call sites read
# ---------------------------------------------------------------------------


def test_complete_result_shape_matches_call_sites() -> None:
    """
    llm-output-cap C12: a reply the provider ended normally ("stop") under a cap of 100
    returns a CompleteResult with its text, model, provider, tokens.input/output,
    duration_ms and cost -- the attribute paths every call site reads -- and raises
    nothing.
    BREAKS: a cap that misreads a normal finish as a cut fails every call.
    """
    usage: dict[str, object] = {
        "prompt_tokens": 10,
        "completion_tokens": 12,
        "total_tokens": 22,
    }
    with _running(_content_handler("Hello from the stub.", usage=usage)) as base_url:
        _write_service("result-shape-svc", base_url)
        result = llm_client.complete(
            prompt="Say hi",
            system_prompt="You are terse.",
            service="result-shape-svc",
            max_tokens=100,
        )

    assert result.text == "Hello from the stub."
    assert result.model == "stub-model"
    assert result.provider == "openai"
    assert result.tokens.input == 10
    assert result.tokens.output == 12
    assert isinstance(result.duration_ms, int)
    assert result.duration_ms >= 0
    # base_url is not openrouter.ai -- no usage.include extension sent, no cost back.
    # The openrouter-shaped counterpart of this assertion is
    # test_complete_extracts_real_cost_for_an_openrouter_shaped_base_url below.
    assert result.cost is None


def test_a_reply_ended_at_the_cap_raises_reply_cut_after_metering_its_cost() -> None:
    """
    llm-output-cap C1: a reply the provider ended with finish_reason "length" at 40
    completion tokens, with a priced usage as OpenRouter returns it, called with
    max_tokens 50 inside a metered_spend block: the request carries
    max_completion_tokens 50, complete() raises ReplyCut whose cap is 50 and whose
    result carries the reply's model, output tokens and cost, its message names the
    cap, and the meter holds the call's cost.
    BREAKS: an uncapped request lets a runaway reply bill 65,536 tokens, and a cut
    reply returned as a result is parsed, stored or dropped as if it were complete.
    """
    requests: list[dict[str, object]] = []
    usage: dict[str, object] = {
        "prompt_tokens": 900,
        "completion_tokens": 40,
        "total_tokens": 940,
        "cost": 0.00042,
    }
    handler = _content_handler(
        '{"synthesis": "the reply ran o',
        finish_reason="length",
        usage=usage,
        requests=requests,
    )
    with _running(handler) as base_url:
        _write_service("cut-svc", base_url)
        with llm_client.metered_spend() as spend:
            with pytest.raises(llm_client.ReplyCut) as cut:
                llm_client.complete(
                    prompt="Say a lot", service="cut-svc", max_tokens=50
                )

    assert len(requests) == 1
    assert requests[0]["max_completion_tokens"] == 50
    assert "max_tokens" not in requests[0]
    assert cut.value.cap == 50
    assert cut.value.result.model == "stub-model"
    assert cut.value.result.tokens.output == 40
    assert cut.value.result.cost == pytest.approx(0.00042)
    assert "output cap of 50 tokens" in str(cut.value)
    assert spend.total == pytest.approx(0.00042)


def test_complete_refuses_a_missing_or_non_positive_cap_before_any_request() -> None:
    """
    llm-output-cap C2: complete() called with no max_tokens raises TypeError, and with
    max_tokens None or 0 raises ValueError naming max_tokens, and the server receives
    no request for any of the three.
    BREAKS: a call site that forgets its cap sends an unbounded request again.
    """
    requests: list[dict[str, object]] = []
    with _running(_content_handler("ok", requests=requests)) as base_url:
        _write_service("uncapped-svc", base_url)
        with pytest.raises(TypeError):
            llm_client.complete(prompt="hi", service="uncapped-svc")  # type: ignore[call-arg]  # ty: ignore[missing-argument]  # deliberately missing
        with pytest.raises(ValueError, match="max_tokens"):
            llm_client.complete(prompt="hi", service="uncapped-svc", max_tokens=None)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]  # deliberately invalid
        with pytest.raises(ValueError, match="max_tokens"):
            llm_client.complete(prompt="hi", service="uncapped-svc", max_tokens=0)

    assert len(requests) == 0


# ---------------------------------------------------------------------------
# SC-3: OpenRouter's usage.include cost survives the round trip into
# CompleteResult.cost -- gate-reachable, no network, no live credentials.
#
# _is_openrouter() matches the literal substring "openrouter.ai" in base_url, which is
# also the actual network destination httpx2 would connect to -- a local stub bound to
# 127.0.0.1 can never satisfy it, so this test drives complete() against a real
# openrouter.ai-shaped base_url (identical in shape to a real
# OpenRouter service) and fakes only the wire: httpx2.Client.send, the openai SDK's
# own vendored httpx, not any prismis_daemon code. resolve_service(), _is_openrouter()
# and the extra_body branch in complete() all run for real; only the TCP connection is
# stood in for. This also proves openai's CompletionUsage pydantic model preserves an
# unmodeled "cost" key from the provider's JSON rather than silently dropping it --
# nothing here would pass if it didn't.
# ---------------------------------------------------------------------------


def _openrouter_response(request: httpx2.Request, *, cost: float) -> httpx2.Response:
    payload = {
        "id": "or-completion",
        "object": "chat.completion",
        "model": "openai/gpt-5.6-luna",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "ok"},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "cost": cost,
        },
    }
    return httpx2.Response(
        200,
        request=request,
        headers={"content-type": "application/json"},
        content=json.dumps(payload).encode(),
    )


def test_is_openrouter_matches_the_real_services_toml_shape() -> None:
    """The gate itself, in isolation: matches OpenRouter's real base_url, not
    api.openai.com's, and not an arbitrary substring collision."""
    assert llm_client._is_openrouter("https://openrouter.ai/api/v1") is True
    assert llm_client._is_openrouter("https://api.openai.com/v1") is False
    assert llm_client._is_openrouter("http://127.0.0.1:8080/v1") is False


def test_complete_extracts_real_cost_for_an_openrouter_shaped_base_url() -> None:
    """SC-3: complete() sends the usage.include extra_body to an openrouter.ai base_url
    and returns the provider's real cost on CompleteResult.cost -- proven end to end
    (gate, extra_body, response parsing) without a live network call."""
    service = "openrouter-shaped-svc"
    _write_service(service, "https://openrouter.ai/api", model="openai/gpt-5.6-luna")

    sent_requests: list[httpx2.Request] = []

    def _fake_send(
        _self: httpx2.Client, request: httpx2.Request, **_kw: object
    ) -> httpx2.Response:
        sent_requests.append(request)
        return _openrouter_response(request, cost=9.2e-06)

    with patch.object(httpx2.Client, "send", _fake_send):
        result = llm_client.complete(prompt="hi", service=service, max_tokens=100)

    assert len(sent_requests) == 1
    sent_body = json.loads(sent_requests[0].content)
    assert sent_body.get("usage") == {"include": True}, (
        "the usage.include extension must reach the real outgoing request body"
    )
    assert result.cost == 9.2e-06
    assert result.text == "ok"


def test_complete_does_not_send_extra_body_to_a_non_openrouter_base_url() -> None:
    """Control for the test above: an api.openai.com-shaped base_url gets no
    usage.include extension in the request at all -- not merely an ignored one."""
    service = "openai-shaped-svc"
    _write_service(service, "https://api.openai.com", model="gpt-4.1-mini")

    sent_requests: list[httpx2.Request] = []

    def _fake_send(
        _self: httpx2.Client, request: httpx2.Request, **_kw: object
    ) -> httpx2.Response:
        sent_requests.append(request)
        payload = {
            "id": "oa-completion",
            "object": "chat.completion",
            "model": "gpt-4.1-mini",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
        }
        return httpx2.Response(
            200,
            request=request,
            headers={"content-type": "application/json"},
            content=json.dumps(payload).encode(),
        )

    with patch.object(httpx2.Client, "send", _fake_send):
        result = llm_client.complete(prompt="hi", service=service, max_tokens=100)

    assert len(sent_requests) == 1
    sent_body = json.loads(sent_requests[0].content)
    assert "usage" not in sent_body
    assert result.cost is None


# ---------------------------------------------------------------------------
# SC-4: a 429 raises, circuit_breaker.is_quota_error recognizes it, and the
# service's breaker opens on the third failure.
# ---------------------------------------------------------------------------


def _rate_limited_handler() -> type[http.server.BaseHTTPRequestHandler]:
    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            if not self.path.endswith("/chat/completions"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = json.dumps(
                {
                    "error": {
                        "message": "Rate limit exceeded",
                        "type": "rate_limit_error",
                    }
                }
            ).encode()
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            # Tells the openai SDK's own retry loop not to retry: this test drives
            # exactly three calls through summarize_with_analysis and needs each one
            # to reach the circuit breaker as a single failure, not be absorbed by the
            # SDK's built-in exponential-backoff retries (max_retries=3 in
            # llm_client._client_for) before it ever gets here.
            self.send_header("x-should-retry", "false")
            self.end_headers()
            self.wfile.write(body)

    return _Handler


def test_quota_error_raises_and_opens_circuit_after_third_call() -> None:
    """SC-4: three 429s each raise, is_quota_error recognizes them, breaker opens."""
    service = "quota-svc"
    raised: list[Exception] = []

    with _running(_rate_limited_handler()) as base_url:
        _write_service(service, base_url)
        summarizer = ContentSummarizer(service)

        for _ in range(3):
            with pytest.raises(openai.APIStatusError) as exc_info:
                summarizer.summarize_with_analysis(
                    content="An article long enough to summarize.", title="T"
                )
            raised.append(exc_info.value)

    assert len(raised) == 3
    breaker = get_circuit_breaker(service)
    for err in raised:
        assert breaker.is_quota_error(err), (
            f"is_quota_error must recognize {err!r} as a quota error"
        )
    assert breaker.get_status()["state"] == "open", (
        "breaker must be open after the third quota error"
    )


def _llm_call_events(action: str) -> list[dict[str, object]]:
    """Every llm.call event for `action` this test logged, read back from the real
    observability JSONL files under the sealed XDG_DATA_HOME."""
    return [
        event
        for path in sorted(get_logger().base_dir.glob("*_events.jsonl"))
        for event in map(json.loads, path.read_text().splitlines())
        if event.get("event") == "llm.call" and event.get("action") == action
    ]


def test_cut_calls_through_the_breaker_log_cut_and_never_count_a_failure() -> None:
    """
    llm-output-cap C4: three calls through call_llm_with_circuit_breaker, action
    "summarize" and max_tokens 30, to a server answering every call finish_reason
    "length" at 30 completion tokens: each raises ReplyCut, the log holds three
    llm.call events with status "cut", tokens.completion 30, max_tokens 30 and the
    reply's model, none "error" or "success", and the circuit stays closed at
    failure_count 0.
    BREAKS: a cut logged as a success hides it; one logged as a plain error loses
    what it spent; one counted by the breaker stops every call to a healthy service.
    """
    service = "cut-breaker-svc"
    usage: dict[str, object] = {
        "prompt_tokens": 10,
        "completion_tokens": 30,
        "total_tokens": 40,
    }
    handler = _content_handler(
        '{"summary": "cut sho', finish_reason="length", usage=usage
    )
    with _running(handler) as base_url:
        _write_service(service, base_url)
        for _ in range(3):
            with pytest.raises(llm_client.ReplyCut):
                call_llm_with_circuit_breaker(
                    service, "system", "user", "summarize", max_tokens=30
                )

    events = _llm_call_events("summarize")
    assert [e["status"] for e in events] == ["cut", "cut", "cut"]
    for event in events:
        assert event["model"] == "stub-model"
        assert event["tokens"] == {"prompt": 10, "completion": 30, "total": 40}
        assert event["max_tokens"] == 30
    breaker = get_circuit_breaker(service)
    assert breaker.state is CircuitState.CLOSED
    assert breaker.failure_count == 0


# ---------------------------------------------------------------------------
# SC-5: complete() works from inside a running event loop and from a plain thread.
# ---------------------------------------------------------------------------


def test_complete_works_inside_running_event_loop_and_plain_thread() -> None:
    """SC-5: neither call site raises "cannot be called from a running event loop"."""
    with _running(_content_handler("ok from stub")) as base_url:
        _write_service("event-loop-svc", base_url)

        async def _call_inside_loop() -> CompleteResult:
            # Mirrors api.py's async handlers calling the LLM synchronously from
            # inside a running loop (F-ASYNC) -- complete() is a plain sync call.
            return llm_client.complete(
                prompt="hi", service="event-loop-svc", max_tokens=100
            )

        result_from_loop = asyncio.run(_call_inside_loop())

        thread_results: list[CompleteResult] = []

        def _call_in_thread() -> None:
            thread_results.append(
                llm_client.complete(
                    prompt="hi", service="event-loop-svc", max_tokens=100
                )
            )

        thread = threading.Thread(target=_call_in_thread)
        thread.start()
        thread.join(timeout=10)

    assert result_from_loop.text == "ok from stub"
    assert len(thread_results) == 1
    assert thread_results[0].text == "ok from stub"


# ---------------------------------------------------------------------------
# F-1-4: response_format actually reaches the outgoing request when json=True, and is
# absent when it's not -- the SDK-level mechanism behind SC-6's call
# sites: the summarizer and context_analyzer modules. Same
# wire-level technique as the extra_body tests above: patch httpx2.Client.send and
# assert on the real serialized request body. Every _content_handler-backed test below
# reads and discards the request body without inspecting it, so on its own the SC-6
# suite would pass identically with a wrong TypedDict shape, a wrong field name, or an
# inverted `if json` condition -- these two tests are what actually proves the
# response_format branch, not just complete()'s parsing of a pre-programmed reply.
# ---------------------------------------------------------------------------


def test_complete_sends_response_format_json_object_when_json_true() -> None:
    """F-1-4: json=True reaches the real request as
    response_format={"type": "json_object"}."""
    service = "json-true-wire-svc"
    _write_service(service, "https://wire-check.invalid", model="stub-model")

    sent_requests: list[httpx2.Request] = []

    def _fake_send(
        _self: httpx2.Client, request: httpx2.Request, **_kw: object
    ) -> httpx2.Response:
        sent_requests.append(request)
        return httpx2.Response(
            200,
            request=request,
            headers={"content-type": "application/json"},
            content=_completion_body("{}"),
        )

    with patch.object(httpx2.Client, "send", _fake_send):
        llm_client.complete(prompt="hi", service=service, json=True, max_tokens=100)

    assert len(sent_requests) == 1
    sent_body = json.loads(sent_requests[0].content)
    assert sent_body.get("response_format") == {"type": "json_object"}, (
        "json=True must reach the real outgoing request body as response_format"
    )


def test_complete_omits_response_format_when_json_false() -> None:
    """Control for the test above: the default json=False sends no response_format
    key at all -- not merely one the provider happens to ignore."""
    service = "json-false-wire-svc"
    _write_service(service, "https://wire-check.invalid", model="stub-model")

    sent_requests: list[httpx2.Request] = []

    def _fake_send(
        _self: httpx2.Client, request: httpx2.Request, **_kw: object
    ) -> httpx2.Response:
        sent_requests.append(request)
        return httpx2.Response(
            200,
            request=request,
            headers={"content-type": "application/json"},
            content=_completion_body("ok"),
        )

    with patch.object(httpx2.Client, "send", _fake_send):
        llm_client.complete(prompt="hi", service=service, max_tokens=100)

    assert len(sent_requests) == 1
    sent_body = json.loads(sent_requests[0].content)
    assert "response_format" not in sent_body


# ---------------------------------------------------------------------------
# SC-6: JSON extraction tolerates a ```json fence, and a no-JSON reply is logged at
# ERROR with its first 200 chars before each of the four former json=True sites
# returns None or raises.
# ---------------------------------------------------------------------------


def test_json_extraction_extract_json_strips_fence() -> None:
    fenced = 'Here is the analysis:\n```json\n{"a": 1, "b": [2, 3]}\n```\n'
    assert llm_client.extract_json(fenced) == {"a": 1, "b": [2, 3]}
    assert llm_client.extract_json('{"a": 1}') == {"a": 1}
    assert llm_client.extract_json("not json at all") is None


_SUMMARIZER_PAYLOAD = {
    "summary": "Brief summary.",
    "reading_summary": "Longer reading summary.",
    "alpha_insights": ["insight one"],
    "patterns": ["pattern one"],
    "entities": ["entity"],
    "quotes": [],
}


def test_json_extraction_summarizer_parses_fenced_reply() -> None:
    fenced = "Here you go:\n```json\n" + json.dumps(_SUMMARIZER_PAYLOAD) + "\n```\n"
    with _running(_content_handler(fenced)) as base_url:
        _write_service("json-summarizer-ok", base_url)
        summary = ContentSummarizer("json-summarizer-ok").summarize_with_analysis(
            content="Article body long enough to summarize.", title="T"
        )

    assert summary is not None
    assert summary.summary == "Brief summary."
    assert summary.alpha_insights == ["insight one"]


def test_json_extraction_summarizer_no_json_logs_and_returns_none(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _running(_content_handler("Sorry, I can't help with that.")) as base_url:
        _write_service("json-summarizer-fail", base_url)
        with caplog.at_level(logging.ERROR):
            summary = ContentSummarizer("json-summarizer-fail").summarize_with_analysis(
                content="Article body long enough to summarize.", title="T"
            )

    assert summary is None
    assert "Sorry, I can't help with that" in caplog.text


def test_json_extraction_context_analyzer_parses_fenced_reply() -> None:
    payload: dict[str, object] = {"suggested_topics": []}
    fenced = "```json\n" + json.dumps(payload) + "\n```"
    with _running(_content_handler(fenced)) as base_url:
        _write_service("json-context-ok", base_url)
        result = ContextAnalyzer("json-context-ok").analyze_flagged_items(
            flagged_items=[{"title": "T", "summary": "S", "source_name": "src"}],
            context_text="## High Priority Topics\n- x\n",
        )

    assert result == {"suggested_topics": []}


def test_json_extraction_context_analyzer_no_json_logs_and_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _running(_content_handler("Nope, no JSON here.")) as base_url:
        _write_service("json-context-fail", base_url)
        with caplog.at_level(logging.ERROR), pytest.raises(ValueError):
            ContextAnalyzer("json-context-fail").analyze_flagged_items(
                flagged_items=[{"title": "T", "summary": "S", "source_name": "src"}],
                context_text="## High Priority Topics\n- x\n",
            )

    assert "Nope, no JSON here" in caplog.text


def test_context_analysis_cut_at_its_cap_raises_reply_cut() -> None:
    """
    llm-output-cap C9: a complete, valid suggested_topics reply ended with
    finish_reason "length": the request carries max_completion_tokens 3000 and the
    analyzer raises ReplyCut rather than returning the suggestions.
    BREAKS: a cut list of suggestions reaches the operator as the whole list.
    """
    requests: list[dict[str, object]] = []
    reply = json.dumps(
        {
            "suggested_topics": [
                {"topic": "Rust", "section": "high", "rationale": "Upvoted twice."}
            ]
        }
    )
    handler = _content_handler(reply, finish_reason="length", requests=requests)
    with _running(handler) as base_url:
        _write_service("context-cut", base_url)
        with pytest.raises(llm_client.ReplyCut):
            ContextAnalyzer("context-cut").analyze_flagged_items(
                flagged_items=[{"title": "T", "summary": "S", "source_name": "src"}],
                context_text="## High Priority Topics\n- x\n",
            )

    assert [r["max_completion_tokens"] for r in requests] == [3000]


# ---------------------------------------------------------------------------
# SC-7: startup validation verifies the configured model, not just the endpoint.
# ---------------------------------------------------------------------------


def _models_handler(
    ids: list[str],
) -> type[http.server.BaseHTTPRequestHandler]:
    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if not self.path.endswith("/models"):
                self.send_error(404)
                return
            payload = {
                "object": "list",
                "data": [{"id": i, "object": "model"} for i in ids],
            }
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return _Handler


def test_health_check_missing_model_fails_naming_service_and_model() -> None:
    """SC-7: a reachable service whose configured model is absent fails, naming both."""
    service = "missing-model-svc"
    with _running(_models_handler(["some-other-model"])) as base_url:
        _write_service(service, base_url, model="the-configured-model")

        with pytest.raises(llm_client.ConfigError) as exc_info:
            llm_client.health_check(service=service)

    message = str(exc_info.value)
    assert service in message
    assert "the-configured-model" in message


def test_health_check_passes_when_model_is_listed() -> None:
    """Control for the test above: health_check() is silent when the model exists."""
    service = "present-model-svc"
    with _running(_models_handler(["present-model", "another-model"])) as base_url:
        _write_service(service, base_url, model="present-model")

        llm_client.health_check(service=service)  # must not raise


# ---------------------------------------------------------------------------
# The anthropic adapter: a service with adapter = "anthropic" goes through the
# anthropic SDK's Messages call. `messages_server` plays the Messages endpoint, the
# provider boundary; complete() and call_llm_with_circuit_breaker run for real.
# ---------------------------------------------------------------------------


def test_anthropic_complete_sends_adaptive_thinking_and_effort_and_meters_its_priced_cost(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    C17: complete() on an anthropic-adapter service on claude-haiku-5-5, given effort
    "medium", sends a Messages request carrying thinking {type: adaptive} and
    output_config.effort medium, and prices its 2,000 input and 3,000 output tokens at
    $0.10 / $0.50 per MTok: 0.0017, added to the open metered_spend.
    BREAKS: sending every service through the openai SDK makes no Messages request and
    returns cost None.
    """
    write_anthropic_service(
        isolated_xdg_env.parent, "local-claude", messages_server.url, "claude-haiku-5-5"
    )
    messages_server.answer = lambda body: messages_reply(
        '{"ok": true}', model=body["model"], input_tokens=2_000, output_tokens=3_000
    )

    with llm_client.metered_spend() as spend:
        result = llm_client.complete(
            prompt="Compile these",
            service="local-claude",
            effort="medium",
            max_tokens=16_000,
        )

    assert len(messages_server.requests) == 1
    sent = messages_server.requests[0]
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["output_config"] == {"effort": "medium"}
    assert sent["model"] == "claude-haiku-5-5"
    assert result.text == '{"ok": true}', "only the text block is the answer"
    assert result.provider == "anthropic"
    assert result.cost == pytest.approx(2_000 * 0.10 / 1e6 + 3_000 * 0.50 / 1e6)
    assert result.cost == pytest.approx(0.0017)
    assert spend.total == pytest.approx(0.0017)


def test_anthropic_complete_sends_disabled_thinking_and_a_json_schema_output_format(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    story-writing C16: complete() on an anthropic-adapter service, given thinking
    "disabled", a JSON schema and max_tokens 8000, sends a Messages request
    carrying thinking {type: disabled}, output_config.format {type: json_schema,
    schema} beside its effort, and max_tokens 8000.
    BREAKS: a condense call that thinks spends its cap on thinking, and one with no
    schema answers prose the writer cannot read.
    """
    write_anthropic_service(
        isolated_xdg_env.parent,
        "claude-schema",
        messages_server.url,
        "claude-haiku-5-5",
    )
    schema: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["claims"],
        "properties": {"claims": {"type": "array", "items": {"type": "string"}}},
    }

    llm_client.complete(
        prompt="Condense this item.",
        service="claude-schema",
        max_tokens=8_000,
        effort="low",
        thinking="disabled",
        schema=schema,
    )

    assert len(messages_server.requests) == 1
    sent = messages_server.requests[0]
    assert sent["thinking"] == {"type": "disabled"}
    assert sent["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": schema},
    }
    assert sent["max_tokens"] == 8_000


def test_an_anthropic_reply_ended_at_the_cap_raises_reply_cut_after_metering_it(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    llm-output-cap C3: an anthropic-adapter service on claude-haiku-5-5 whose Messages
    endpoint answers stop_reason "max_tokens" with 2,000 input and 300 output tokens,
    called with max_tokens 300 and effort "medium" inside a metered_spend block: the
    request carries max_tokens 300, complete() raises ReplyCut whose cap is 300 and
    whose result costs 2000 x 0.10 / 1e6 + 300 x 0.50 / 1e6, and the meter holds it.
    BREAKS: a cut compile returned as a result leaves each caller to notice the cut
    itself, and one that does not stores the front of a reply as a whole one.
    """
    write_anthropic_service(
        isolated_xdg_env.parent, "claude-cut", messages_server.url, "claude-haiku-5-5"
    )
    messages_server.answer = lambda body: messages_reply(
        '{"questions": [',
        model=body["model"],
        input_tokens=2_000,
        output_tokens=300,
        stop_reason="max_tokens",
    )

    with llm_client.metered_spend() as spend:
        with pytest.raises(llm_client.ReplyCut) as cut:
            llm_client.complete(
                prompt="Compile these",
                service="claude-cut",
                max_tokens=300,
                effort="medium",
            )

    assert len(messages_server.requests) == 1
    assert messages_server.requests[0]["max_tokens"] == 300
    assert cut.value.cap == 300
    assert cut.value.result.cost == pytest.approx(2_000 * 0.10 / 1e6 + 300 * 0.50 / 1e6)
    assert cut.value.result.cost == pytest.approx(0.00035)
    assert spend.total == pytest.approx(0.00035)


def test_an_anthropic_call_is_priced_by_the_model_it_requested_not_the_id_echoed_back(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    C17: a claude-haiku-5-5 service whose provider answers with a dated model id is
    still priced at claude-haiku-5-5's rate and metered, the id the price table and the
    bill are keyed on; the echoed id is kept as the result's model.
    BREAKS: pricing by the echoed id finds no table entry, so every compile records
    cost None and the meter misses it.
    """
    write_anthropic_service(
        isolated_xdg_env.parent, "local-claude", messages_server.url, "claude-haiku-5-5"
    )
    messages_server.answer = lambda body: messages_reply(
        "ok",
        model="claude-haiku-5-5-20261201",
        input_tokens=2_000,
        output_tokens=3_000,
    )

    with llm_client.metered_spend() as spend:
        result = llm_client.complete(
            prompt="Compile these", service="local-claude", max_tokens=16_000
        )

    assert result.model == "claude-haiku-5-5-20261201"
    assert result.cost == pytest.approx(0.0017)
    assert spend.total == pytest.approx(0.0017)


@pytest.mark.parametrize(
    ("model", "input_tokens", "output_tokens", "expected"),
    [
        ("claude-unlisted-9", 2_000, 3_000, None),
        ("claude-haiku-5-5", 120_000, 1_000, 120_000 * 0.50 / 1e6 + 1_000 * 2.50 / 1e6),
    ],
    ids=["unlisted-model-unpriced", "long-prompt-higher-rate"],
)
def test_anthropic_cost_comes_from_the_price_table_by_model_and_prompt_size(
    isolated_xdg_env: Path,
    messages_server: MessagesServer,
    model: str,
    input_tokens: int,
    output_tokens: int,
    expected: float | None,
) -> None:
    """
    C18: a model the price table does not list returns cost None, as an unpriced
    OpenRouter call does, and adds nothing to the meter; a claude-haiku-5-5 prompt of
    over 100,000 tokens is priced at the $0.50 / $2.50 per MTok rate.
    BREAKS: a guessed price for an unlisted model records a cost nobody billed; the
    base rate on a long prompt under-records it by five times.
    """
    write_anthropic_service(
        isolated_xdg_env.parent, "claude-priced", messages_server.url, model
    )
    messages_server.answer = lambda body: messages_reply(
        "ok",
        model=body["model"],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )

    with llm_client.metered_spend() as spend:
        result = llm_client.complete(
            prompt="hi", service="claude-priced", max_tokens=16_000
        )

    assert len(messages_server.requests) == 1
    if expected is None:
        assert result.cost is None
        assert spend.total == 0.0
    else:
        assert result.cost == pytest.approx(expected)
        assert spend.total == pytest.approx(expected)


def test_an_anthropic_429_raises_the_breakers_quota_error_and_counts_a_quota_failure(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    C19: an anthropic-adapter service whose provider answers HTTP 429, called through
    call_llm_with_circuit_breaker, raises QuotaError carrying status 429 from the SDK's
    own error, and the service's breaker counts one quota failure.
    BREAKS: an unmapped SDK error leaves the breaker to guess from text, and a quota
    refusal the breaker does not count never opens the circuit.
    """
    write_anthropic_service(
        isolated_xdg_env.parent, "claude-quota", messages_server.url, "claude-haiku-5-5"
    )
    messages_server.answer = lambda body: messages_error(429)

    with pytest.raises(QuotaError) as exc_info:
        call_llm_with_circuit_breaker(
            "claude-quota",
            "system",
            "user",
            "interest_compile",
            effort="medium",
            max_tokens=16_000,
        )

    assert len(messages_server.requests) == 1
    assert exc_info.value.status_code == 429
    assert isinstance(exc_info.value.__cause__, anthropic.RateLimitError)
    assert get_circuit_breaker("claude-quota").failure_count == 1


def test_an_anthropic_service_health_check_lists_the_models_endpoint(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> None:
    """
    INVARIANT: health_check on an anthropic-adapter service asks Anthropic's model list,
               and names the service and model when the model is not on it
    BREAKS: checking an anthropic service through the openai SDK reports a working key
            unreachable at every startup
    """
    write_anthropic_service(
        isolated_xdg_env.parent, "claude-health", messages_server.url, "claude-gone-1"
    )
    messages_server.models = ["claude-haiku-5-5"]

    with pytest.raises(llm_client.ConfigError) as exc_info:
        llm_client.health_check(service="claude-health")

    assert "claude-health" in str(exc_info.value)
    assert "claude-gone-1" in str(exc_info.value)
    messages_server.models = ["claude-gone-1"]
    llm_client.health_check(service="claude-health")  # listed: must not raise
