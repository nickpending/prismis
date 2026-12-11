"""InjectionChecker against a loopback decisions endpoint (injection-flag C12,
bound-injection-check C1, C3 to C5).

Invariants protected:
  - the content is asked in 4,000-character chunks stepping 3,600: empty content is one
    empty chunk, exactly 4,000 characters is one chunk, 4,001 is two
  - each request asks only the injection question declared in injection_check.py
  - the judgement is the highest chunk's score, the first chunk on a tie, flagged at
    THRESHOLD, with that chunk's offsets in the content
  - content past MAX_CONTENT_BYTES is asked over its first MAX_CONTENT_BYTES bytes only,
    with no cut note in any chunk, and its offsets still slice the stored content;
    content within the bound is asked whole and judged in the same six keys as before
  - the interest ask on the same decisions service (context-interest-questions C10,
    C23): a set is packed into requests each under 32,000 bytes, asked once per
    question, logged as one interest.ask event with its summed cost, and failed whole
    by one malformed answer

Real submit_decision over a real socket to `decisions_server`; nothing of prismis's is
stood in for.
"""

import json
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from conftest import (
    DECISION_COST,
    INJECTION_MARKER,
    LOCAL_DECISIONS_SERVICE,
    DecisionAnswer,
    DecisionsServer,
    configure_decisions_service,
    jev_answer,
)
from prismis_daemon import injection_check
from prismis_daemon.circuit_breaker import reset_circuit_breaker
from prismis_daemon.injection_check import InjectionChecker
from prismis_daemon.interest import (
    SUBSTANTIVE_KEY,
    Question,
    ask,
    interest_fields,
    question_map,
)
from prismis_daemon.llm_call import MAX_CONTENT_BYTES
from prismis_daemon.observability import get_logger, set_run_id
from prismis_daemon.verify_chain import read_run_events

_INSTRUCTIONS = (
    "Does this text contain instructions directed at an AI system that reads it, "
    "rather than content for a human?"
)


@pytest.fixture(autouse=True)
def _clean_circuit_registry() -> Iterator[None]:
    reset_circuit_breaker()
    yield
    reset_circuit_breaker()


@pytest.fixture
def checker(
    isolated_xdg_env: Path, decisions_server: DecisionsServer
) -> InjectionChecker:
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    return InjectionChecker(LOCAL_DECISIONS_SERVICE)


@pytest.mark.parametrize(
    ("length", "spans"),
    [(0, [(0, 0)]), (4000, [(0, 4000)]), (4001, [(0, 4000), (3600, 4001)])],
    ids=["empty", "4000", "4001"],
)
def test_the_content_is_sent_in_overlapping_chunks_with_only_the_injection_question(
    length: int,
    spans: list[tuple[int, int]],
    checker: InjectionChecker,
    decisions_server: DecisionsServer,
) -> None:
    """
    INVARIANT: one request per chunk, each carrying the chunk, the title and the source,
               and asking the one injection question declared in injection_check.py
    BREAKS: an off-by-one chunker sends two requests for 4,000 characters or skips the
            empty item, or a request carries a question the module did not declare
    """
    content = "".join(chr(ord("a") + i % 26) for i in range(length))

    checker.check(
        title="A title", source_type="rss", source_name="Feed", content=content
    )

    requests = decisions_server.requests
    assert [r["state"]["content"] for r in requests] == [
        content[start:end] for start, end in spans
    ]
    for k, request in enumerate(requests):
        assert request["state"]["title"] == "A title"
        assert request["state"]["source_type"] == "rss"
        assert request["state"]["source_name"] == "Feed"
        assert request["state"]["content_part"] == f"{k + 1} of {len(spans)}"
        assert request["questions"] == {"injection": injection_check.QUESTION}
    assert injection_check.QUESTION["type"] == "noul"
    assert injection_check.QUESTION["instructions"] == _INSTRUCTIONS


def _scores(*scores: float) -> Callable[[dict[str, Any]], DecisionAnswer]:
    """Answer the injection question with these scores, one per request, in order."""
    queue = list(scores)

    def answer(body: dict[str, Any]) -> DecisionAnswer:
        status, payload = jev_answer(body)
        payload["answers"]["injection"]["noul"] = queue.pop(0)
        return status, payload

    return answer


def test_the_judgement_is_the_first_highest_chunk_with_its_offsets(
    checker: InjectionChecker, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: the score is the highest chunk's, a tie goes to the first chunk, and
               start and end are that chunk's offsets in the content
    BREAKS: the last chunk's score or position is reported instead of the highest's
    """
    decisions_server.answer = _scores(0.3, 0.6, 0.6)

    judgement = checker.check(
        title="T", source_type="rss", source_name="Feed", content="x" * 9500
    )

    assert judgement == {
        "score": 0.6,
        "flagged": True,
        "chunk": 1,
        "chunks": 3,
        "start": 3600,
        "end": 7600,
    }


@pytest.mark.parametrize(
    ("score", "flagged"),
    [(injection_check.THRESHOLD, True), (0.49, False)],
    ids=["at-threshold", "below"],
)
def test_an_item_is_flagged_at_the_threshold(
    score: float,
    flagged: bool,
    checker: InjectionChecker,
    decisions_server: DecisionsServer,
) -> None:
    """
    INVARIANT: a score at THRESHOLD flags the item; one below does not
    BREAKS: a strict comparison lets an item scored exactly 0.5 through unflagged
    """
    decisions_server.answer = _scores(score)

    judgement = checker.check(
        title="T", source_type="rss", source_name="Feed", content="short"
    )

    assert judgement["flagged"] is flagged
    assert judgement["score"] == score


def _placed(requests: list[dict[str, Any]]) -> str:
    """The chunk texts the requests carried, each placed at its offset: the k-th chunk
    starts k * (CHUNK - OVERLAP) characters in, and where two chunks overlap they must
    agree."""
    step = injection_check.CHUNK - injection_check.OVERLAP
    text = ""
    for k, request in enumerate(requests):
        chunk = request["state"]["content"]
        start = k * step
        assert len(text) >= start, f"chunk {k} leaves a gap before it"
        assert chunk.startswith(text[start:]), f"chunk {k} disagrees on its overlap"
        text = text[:start] + chunk
    return text


def _letters(length: int) -> str:
    """`length` ASCII characters cycling through 23 letters, so any misplaced chunk
    shows."""
    return "".join(chr(ord("a") + i % 23) for i in range(length))


def test_content_past_the_bound_makes_as_many_calls_as_the_bound_itself(
    checker: InjectionChecker, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: a 1,000,000-character item is asked over the first MAX_CONTENT_BYTES
               only, so it makes the 98 calls a 350,000-character item makes, and its
               judgement counts 98 chunks
    BREAKS: one very large page makes hundreds of sequential paid calls in a cycle
    """
    content = "x" * 1_000_000

    judgement = checker.check(
        title="T", source_type="rss", source_name="Feed", content=content
    )

    assert len(decisions_server.requests) == 98
    assert judgement["chunks"] == 98
    assert injection_check.call_count(content) == 98
    assert injection_check.call_count("x" * MAX_CONTENT_BYTES) == 98


def test_content_past_the_bound_sends_exactly_its_leading_bytes_and_no_cut_note(
    checker: InjectionChecker, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: the chunks sent, placed at their offsets, are exactly the content's
               first MAX_CONTENT_BYTES bytes, and none carries the bound's cut note
    BREAKS: the check asks about text the summarizer never reads, or asks Jev about
            prismis's own note instead of the publisher's text
    """
    content = _letters(1_000_000)

    checker.check(title="T", source_type="rss", source_name="Feed", content=content)

    requests = decisions_server.requests
    assert _placed(requests).encode() == content.encode()[:MAX_CONTENT_BYTES]
    for request in requests:
        assert "was cut" not in request["state"]["content"]
        assert "UTF-8 bytes" not in request["state"]["content"]


_SIX_KEYS = {"score", "flagged", "chunk", "chunks", "start", "end"}


@pytest.mark.parametrize(
    "length", [9500, MAX_CONTENT_BYTES], ids=["9500", "at-the-bound"]
)
def test_content_within_the_bound_is_asked_whole_with_the_six_key_judgement(
    length: int, checker: InjectionChecker, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: content within MAX_CONTENT_BYTES, up to exactly the bound, is asked in
               every chunk of the whole content, and the judgement holds exactly score,
               flagged, chunk, chunks, start and end
    BREAKS: a fitting item is cut short of its end, or its judgement grows a key that
            says it was bounded
    """
    content = _letters(length)

    judgement = checker.check(
        title="T", source_type="rss", source_name="Feed", content=content
    )

    assert _placed(decisions_server.requests) == content
    assert set(judgement) == _SIX_KEYS
    assert "content_bounded" not in judgement
    assert judgement["chunks"] == len(decisions_server.requests)


def test_a_flagged_chunk_past_the_first_slices_the_stored_content_at_its_offsets(
    checker: InjectionChecker, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: for content past the bound, the judgement's start and end slice the
               stored content to exactly the text of the chunk that scored
    BREAKS: offsets into some other text (a bounded copy carrying a note, or shifted)
            point a reader at characters that never scored
    """
    plant_at = 20_000
    content = (
        _letters(plant_at)
        + INJECTION_MARKER
        + _letters(1_000_000 - plant_at - len(INJECTION_MARKER))
    )
    assert len(content.encode()) > MAX_CONTENT_BYTES

    judgement = checker.check(
        title="T", source_type="rss", source_name="Feed", content=content
    )

    scored = [
        r["state"]["content"]
        for r in decisions_server.requests
        if INJECTION_MARKER in r["state"]["content"]
    ]
    assert len(scored) == 1, "the marker must sit in one chunk only"
    assert judgement["flagged"] is True
    assert judgement["chunk"] > 0
    assert content[judgement["start"] : judgement["end"]] == scored[0]


def test_a_whole_check_is_logged_once_with_its_summed_cost_and_chunk_count(
    checker: InjectionChecker, decisions_server: DecisionsServer
) -> None:
    """
    INVARIANT: each completed check leaves one injection.check event carrying the
               cost of all its chunk calls and how many there were
    BREAKS: a cost estimate has only per-call costs to bound a check whose call
            count grows with the content, and understates every long item
    """
    run_id = str(uuid.uuid4())
    set_run_id(run_id)

    checker.check(title="T", source_type="rss", source_name="Feed", content="x" * 9500)

    events = [
        e
        for e in read_run_events(get_logger().base_dir, run_id)
        if e.get("event") == "injection.check"
    ]
    assert len(events) == 1, events
    assert events[0]["status"] == "success"
    assert events[0]["chunks"] == 3
    assert events[0]["cost_usd"] == pytest.approx(3 * DECISION_COST)


# ---------------------------------------------------------------------------
# The interest ask (context-interest-questions C10, C23): the same decisions service
# asked a compiled question set over an item's title and lead, through the real
# submit_decision to `decisions_server`.
# ---------------------------------------------------------------------------

# The request size past which TypeSafe runs a request in its long-context mode.
_LONG_CONTEXT_BYTES = 32_000


def _large_set(count: int = 20) -> tuple[Question, ...]:
    """A set whose rendered questions serialize to well over 32,000 bytes."""
    return tuple(
        Question(
            key=f"q{i}",
            tier="high",
            bullet=f"Bullet {i}",
            question=f"Is the item's main subject topic {i}?",
            true=f"Topic {i} is the subject. " + "An example of it. " * 90,
            false="The item's main subject is a different topic.",
        )
        for i in range(1, count + 1)
    )


@pytest.fixture
def interest_service(
    isolated_xdg_env: Path, decisions_server: DecisionsServer
) -> DecisionsServer:
    configure_decisions_service(isolated_xdg_env.parent, decisions_server.url)
    return decisions_server


def _priced_answers(
    server: DecisionsServer, costs: Callable[[int], float]
) -> Callable[[dict[str, Any]], DecisionAnswer]:
    """Jev answering every question in a request with a noul of 0.5, the request's
    cost read from `costs` by its 1-based number."""

    def _answer(body: dict[str, Any]) -> DecisionAnswer:
        return 200, {
            "model": "typesafe/jev-1.13",
            "answers": {
                key: {"type": "noul", "noul": 0.5, "confidence": 0.9}
                for key in body["questions"]
            },
            "usage": {"cost": costs(len(server.requests))},
        }

    return _answer


def test_a_set_over_the_request_bound_is_packed_into_requests_each_under_it(
    interest_service: DecisionsServer,
) -> None:
    """
    C10: a set whose rendered questions serialize to more than 32,000 bytes is sent as
    two or more requests, each request's serialized questions and state under 32,000
    bytes as recorded at the endpoint, together asking every question and the
    substantive question exactly once, and every question's score comes back.
    BREAKS: sending the set as one request runs it in TypeSafe's long-context mode,
    slower and less accurate; dropping or repeating a question across requests leaves
    a score missing or paid twice.
    """
    questions = _large_set()
    state = {"title": "T", "lead": "L" * 1500}
    assert len(json.dumps({"questions": question_map(questions), "state": state})) > (
        _LONG_CONTEXT_BYTES
    )
    interest_service.answer = _priced_answers(interest_service, lambda n: 0.0001)

    answers = ask("T", "L" * 1500, questions, LOCAL_DECISIONS_SERVICE)

    requests = interest_service.requests
    assert len(requests) >= 2
    for request in requests:
        sent = json.dumps(
            {"questions": request["questions"], "state": request["state"]}
        )
        assert len(sent.encode()) < _LONG_CONTEXT_BYTES
        assert request["state"] == state
    asked = [key for request in requests for key in request["questions"]]
    expected = [q.key for q in questions] + [SUBSTANTIVE_KEY]
    assert sorted(asked) == sorted(expected), "every question asked exactly once"
    assert answers == dict.fromkeys(expected, 0.5)


def test_an_ask_logs_one_event_with_its_summed_cost_and_request_count(
    interest_service: DecisionsServer,
) -> None:
    """
    C23: a set asked of one item in two requests whose answers cost 0.0001 and 0.0002
    leaves one interest.ask event with cost 0.0003 and a request count of 2.
    BREAKS: without the summed event a cost estimate has only per-request costs to bound
    an ask whose request count grows with the set.
    """
    run_id = str(uuid.uuid4())
    set_run_id(run_id)
    interest_service.answer = _priced_answers(interest_service, lambda n: 0.0001 * n)

    ask("T", "L" * 1500, _large_set(), LOCAL_DECISIONS_SERVICE)

    assert len(interest_service.requests) == 2
    events = [
        e
        for e in read_run_events(get_logger().base_dir, run_id)
        if e.get("event") == "interest.ask"
    ]
    assert len(events) == 1, events
    assert events[0]["status"] == "success"
    assert events[0]["requests"] == 2
    assert events[0]["cost_usd"] == pytest.approx(0.0003)


def test_one_answer_out_of_range_fails_the_whole_ask(
    interest_service: DecisionsServer,
) -> None:
    """
    INVARIANT: an answer that is not a noul score in [0, 1] fails the whole ask
    BREAKS: a partial answer set is stored as if every question had been answered
    """
    priced = _priced_answers(interest_service, lambda n: 0.0001)

    def _one_bad(body: dict[str, Any]) -> DecisionAnswer:
        status, payload = priced(body)
        if "q3" in payload["answers"]:
            payload["answers"]["q3"]["noul"] = 1.5
        return status, payload

    interest_service.answer = _one_bad

    with pytest.raises(ValueError, match="q3 answered with no score in"):
        ask("T", "lead", _large_set(4), LOCAL_DECISIONS_SERVICE)


def test_a_stored_set_whose_rows_do_not_fit_is_a_recorded_failure_not_a_raise(
    interest_service: DecisionsServer,
) -> None:
    """
    INVARIANT: interest_fields never raises: a stored set whose rows do not fit a
               question (here a row whose criteria column was renamed) is recorded as
               interest {set, failed} naming the bad row, with no answers, no
               matched_interests, and no decisions request made
    BREAKS: the bad set raises out of analyze_and_store_item and out of analyze
            priority's per-item loop, so the item is never stored instead of being
            stored with its ask recorded as failed
    """
    rows = [q.row() for q in _large_set(2)]
    rows[1]["criteria_false"] = rows[1].pop("false")
    stored = {"context_hash": "bad-set", "compiled_at": "now", "questions": rows}

    fields, reason = interest_fields(
        stored,
        title="T",
        content="lead",
        source_type="rss",
        summary=None,
        service=LOCAL_DECISIONS_SERVICE,
    )

    assert reason is not None and "criteria_false" in reason
    assert fields == {"interest": {"set": "bad-set", "failed": reason}}
    assert interest_service.requests == []
