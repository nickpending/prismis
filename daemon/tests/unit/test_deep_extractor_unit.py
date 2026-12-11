"""Unit tests for ContentDeepExtractor and _should_deep_extract gate -- task 1.2.

Invariants protected:
- INV-001: deep_extractor keys its circuit breaker off its own service_name, not a
  hardcoded or copy-pasted constant
- SC-2: _should_deep_extract(medium, "high") == False (medium item skips)
Error cases:
- Empty content -> extract() returns None without LLM call
- Malformed JSON from LLM -> extract() returns None
- Missing "synthesis" key -> extract() returns None
- A reply cut at its output cap -> extract() raises ReplyCut (llm-output-cap C7)
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch  # claudex-guard: allow-mock

import pytest

from prismis_daemon import llm_client
from prismis_daemon.circuit_breaker import get_circuit_breaker, reset_circuit_breaker
from prismis_daemon.deep_extractor import CircuitOpenError, ContentDeepExtractor
from prismis_daemon.observability import get_logger
from prismis_daemon.orchestrator import DaemonOrchestrator

# Patch target -- the LLM provider boundary itself, which the constitution permits
# standing in for (llm_core.complete as imported into a prismis_daemon module).
_PATCH_COMPLETE = "prismis_daemon.deep_extractor.complete"  # claudex-guard: allow-mock


@pytest.fixture(autouse=True)
def clean_circuit_registry() -> Iterator[None]:
    """Reset circuit breaker registry before and after each test."""
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


# ---------------------------------------------------------------------------
# Lightweight fake objects — no MagicMock, no external deps. Provider result
# fakes are the constitution's other permitted stand-in (SC-4).
# ---------------------------------------------------------------------------


class _FakeTokens:
    input = 10
    output = 20


class _FakeResult:
    """Minimal stand-in for llm_core CompletionResult."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.model = "gpt-5-mini-test"
        self.tokens = _FakeTokens()
        self.cost = 0.001
        self.duration_ms = 100


# ---------------------------------------------------------------------------
# _should_deep_extract gate -- pure function, tests all branches (SC-2)
# ---------------------------------------------------------------------------


def test_should_deep_extract_high_with_high_threshold() -> None:
    """
    SC-2 / INV-gate: high item + auto_extract="high" -> should extract.
    BREAKS: HIGH items never get deep extraction despite being the primary use-case.
    """
    assert DaemonOrchestrator._should_deep_extract("high", "high") is True


def test_should_deep_extract_medium_skips_with_high_threshold() -> None:
    """
    SC-2: medium item + auto_extract="high" -> must NOT extract.
    BREAKS: Budget waste -- medium items run gpt-5-mini calls they should skip.
    """
    result = DaemonOrchestrator._should_deep_extract("medium", "high")
    assert result is False, (
        "_should_deep_extract must return False for medium when threshold is 'high'"
    )


def test_should_deep_extract_low_skips_with_high_threshold() -> None:
    """Low item + auto_extract="high" -> skip."""
    assert DaemonOrchestrator._should_deep_extract("low", "high") is False


def test_should_deep_extract_all_includes_all_priorities() -> None:
    """auto_extract="all" -> extract for high, medium, low."""
    assert DaemonOrchestrator._should_deep_extract("high", "all") is True
    assert DaemonOrchestrator._should_deep_extract("medium", "all") is True
    assert DaemonOrchestrator._should_deep_extract("low", "all") is True


def test_should_deep_extract_none_threshold_always_skips() -> None:
    """auto_extract="none" or falsy -> never extract regardless of priority."""
    assert DaemonOrchestrator._should_deep_extract("high", "none") is False
    assert DaemonOrchestrator._should_deep_extract("high", "") is False
    assert DaemonOrchestrator._should_deep_extract("high", None) is False  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]  # deliberately invalid input


def test_should_deep_extract_none_priority_skips() -> None:
    """None priority + auto_extract="all" -> skip (un-prioritized items excluded)."""
    # auto_extract="all" only returns True for ("high", "medium", "low") -- not None
    assert DaemonOrchestrator._should_deep_extract(None, "all") is False


def test_should_deep_extract_excluded_source_skips_despite_high() -> None:
    """
    Excluded source type -> skip even at high priority + auto_extract="all".
    BREAKS: low-quality sources (reddit) burn deep-extraction budget anyway.
    """
    assert (
        DaemonOrchestrator._should_deep_extract("high", "all", "reddit", ["reddit"])
        is False
    )
    assert (
        DaemonOrchestrator._should_deep_extract("high", "high", "reddit", ["reddit"])
        is False
    )


def test_should_deep_extract_non_excluded_source_unaffected() -> None:
    """Non-excluded source -> normal priority gating still applies."""
    assert (
        DaemonOrchestrator._should_deep_extract("high", "high", "rss", ["reddit"])
        is True
    )
    assert (
        DaemonOrchestrator._should_deep_extract("medium", "high", "rss", ["reddit"])
        is False
    )


def test_should_deep_extract_empty_exclude_is_current_behavior() -> None:
    """Empty/omitted exclude list -> unchanged gating (backward compatible)."""
    assert DaemonOrchestrator._should_deep_extract("high", "high", "reddit", []) is True
    assert DaemonOrchestrator._should_deep_extract("high", "high", "reddit") is True


# ---------------------------------------------------------------------------
# INV-001: ContentDeepExtractor keys its circuit breaker off self.service_name
# ---------------------------------------------------------------------------


def test_deep_extractor_uses_deep_circuit_breaker() -> None:
    """
    INV-001: extract() must key get_circuit_breaker off self.service_name -- not a
    hardcoded string, and not the light summarizer's service name.
    BREAKS: A copy-paste of the service name silently routes circuit state to
    the light summarizer's circuit; deep failures trip the light pipeline.

    Driven with two distinct real CircuitBreaker instances from the real
    service-keyed registry (get_circuit_breaker), the same registry
    test_circuit_breaker_unit.py exercises directly: open only the breaker keyed to
    the deep extractor's own service name, and leave the light service's name
    closed. If extract() mis-keyed its lookup onto the light service's name -- the
    copy-paste this invariant guards against -- it would find a CLOSED breaker and
    proceed to call the LLM instead of raising CircuitOpenError.
    """
    deep_service = "prismis-openai-deep"
    light_service = "prismis-openai"

    deep_breaker = get_circuit_breaker(deep_service)
    for _ in range(deep_breaker.failure_threshold):
        deep_breaker.record_failure(RuntimeError("insufficient_quota"))
    assert deep_breaker.check_can_proceed() is False, (
        "setup: the deep-keyed breaker must be open"
    )

    light_breaker = get_circuit_breaker(light_service)
    assert light_breaker.check_can_proceed() is True, (
        "setup: the light-keyed breaker must stay closed"
    )

    extractor = ContentDeepExtractor(deep_service)

    with pytest.raises(CircuitOpenError):
        extractor.extract(content="Some article content here.", title="Test")


# ---------------------------------------------------------------------------
# Empty content guard
# ---------------------------------------------------------------------------


def test_extract_empty_content_returns_none_without_llm_call() -> None:
    """
    Empty or whitespace-only content returns None immediately without LLM call.
    BREAKS: LLM called with empty prompt; costs money and produces garbage.
    """
    extractor = ContentDeepExtractor("prismis-openai-deep")
    call_count = [0]

    def fake_complete(**kwargs):
        call_count[0] += 1

    with patch(_PATCH_COMPLETE, side_effect=fake_complete):
        result_empty = extractor.extract(content="")
        result_whitespace = extractor.extract(content="   \n  ")

    assert result_empty is None
    assert result_whitespace is None
    assert call_count[0] == 0, "complete() must not be called for empty content"


# ---------------------------------------------------------------------------
# Malformed JSON from LLM -> returns None (error case from Test Considerations)
# ---------------------------------------------------------------------------


def test_extract_malformed_json_returns_none() -> None:
    """
    Malformed JSON from LLM -> extract() returns None; does NOT raise.
    BREAKS: JSON parse error propagates up; orchestrator's INV-002 catch fires
    but item stored without any LLM failure logged properly.

    Only the LLM boundary (complete()) is stood in for here, per the constitution;
    the circuit breaker and observability logging that surround it run for real,
    closed and unmocked, via the autouse clean_circuit_registry reset above.
    """
    extractor = ContentDeepExtractor("prismis-openai-deep")
    fake_result = _FakeResult("This is not JSON at all")

    with patch(_PATCH_COMPLETE, return_value=fake_result):
        result = extractor.extract(content="Actual article content here.")

    assert result is None, "Malformed JSON must produce None, not raise"


# ---------------------------------------------------------------------------
# Missing "synthesis" key -> returns None (edge case from Test Considerations)
# ---------------------------------------------------------------------------


def test_extract_missing_synthesis_key_returns_none() -> None:
    """
    LLM returns valid JSON but missing "synthesis" key -> extract() returns None.
    BREAKS: KeyError propagates; item stored as extraction error vs. clean None.

    Only the LLM boundary (complete()) is stood in for here, per the constitution;
    the circuit breaker and observability logging that surround it run for real.
    """
    extractor = ContentDeepExtractor("prismis-openai-deep")
    # Valid JSON but no "synthesis" key
    fake_result = _FakeResult(json.dumps({"quotables": ["a quote"], "model": "gpt-5"}))

    with patch(_PATCH_COMPLETE, return_value=fake_result):
        result = extractor.extract(content="Actual article content here.")

    assert result is None, "Missing 'synthesis' key must produce None, not raise"


# ---------------------------------------------------------------------------
# llm-output-cap C7: a deep reply cut at its cap raises, through a real complete()
# against a loopback chat-completions server standing in for the provider.
# ---------------------------------------------------------------------------

# What the two production runaways looked like when they hit 65,536 tokens.
_UNTERMINATED_SYNTHESIS = '{"synthesis": "**Counterintuitive:** the loop kept going and'


@contextmanager
def _length_cut_server(requests: list[dict]) -> Generator[str]:
    """A loopback chat-completions endpoint answering every POST with the unterminated
    synthesis and finish_reason "length", appending each request body to `requests`;
    yields its base URL."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            requests.append(json.loads(raw))
            body = json.dumps(
                {
                    "id": "stub",
                    "object": "chat.completion",
                    "model": "stub-deep-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": _UNTERMINATED_SYNTHESIS,
                            },
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 900,
                        "completion_tokens": 2_000,
                        "total_tokens": 2_900,
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_a_deep_reply_cut_at_its_cap_raises_and_logs_cut(
    isolated_xdg_env: Path,
) -> None:
    """
    llm-output-cap C7: the deep service answers an unterminated synthesis JSON with
    finish_reason "length": the request carries max_completion_tokens 2000, extract
    raises ReplyCut instead of returning None, and the log holds one llm.call event
    with action deep_extract and status "cut".
    BREAKS: the 2026-11-24 and 2026-12-07 runaways -- 65,536 tokens billed, the reply
    dropped as unparseable, and the item indistinguishable from one never extracted.
    """
    requests: list[dict] = []
    with _length_cut_server(requests) as base_url:
        config_path = isolated_xdg_env / "config.toml"
        config_path.write_text(
            config_path.read_text()
            + f'\n[services.deep-cut]\nbase_url = "{base_url}/v1"\nmodel = "m"\n'
        )
        with pytest.raises(llm_client.ReplyCut):
            ContentDeepExtractor("deep-cut").extract(
                content="Actual article content here.", title="T"
            )

    assert [r["max_completion_tokens"] for r in requests] == [2000]
    events = [
        json.loads(line)
        for path in sorted(get_logger().base_dir.glob("*_events.jsonl"))
        for line in path.read_text().splitlines()
    ]
    deep_calls = [
        e
        for e in events
        if e.get("event") == "llm.call" and e.get("action") == "deep_extract"
    ]
    assert [e["status"] for e in deep_calls] == ["cut"]
