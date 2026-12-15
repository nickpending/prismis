"""check_context_md and the context analyzer read context.md through one walk.

Success criteria covered: SC-3 (check_context_md on a missing section, a fence line and
the prompt's output shape), C5 of vote-carveouts (one walk in one module; the analyzer's
topic lists equal what the regex parser it replaced returned, check_context_md's problems
and counts equal what the earlier line walk returned), and C4-C6 of
context-interest-questions (the interest compile reads the counted bullets through the
same walk, assigns keys, tiers and source bullets by code, and refuses a set that
leaves a bullet uncovered or names a bullet id), and C6 of whole-text-read (a set's
identity covers the compile prompt, so a prompt change recompiles the stored set once).
"""

import hashlib
import importlib.util
import json
import os
import random
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from prismis_daemon import llm_client
from prismis_daemon.config import Config
from prismis_daemon.context_analyzer import ContextAnalyzer
from prismis_daemon.context_parser import (
    CONTEXT_COUNTED_SECTIONS,
    REQUIRED_CONTEXT_SECTIONS,
    check_context_md,
    parse_context,
)
from prismis_daemon.interest import (
    CompileRefused,
    InterestServices,
    compile_questions,
    context_bullets,
    context_hash,
)
from prismis_daemon.orchestrator import DaemonOrchestrator
from prismis_daemon.storage import Storage
from conftest import (
    LOCAL_COMPILE_SERVICE,
    LOCAL_LIGHT_SERVICE,
    MessagesAnswer,
    MessagesServer,
    configure_compile_service,
    configure_local_services,
    messages_reply,
)

_CONTEXT_PY = Path(__file__).resolve().parents[3] / "cli" / "src" / "cli" / "context.py"

_GOOD = """# Context

## High Priority Topics
- Local LLM inference breakthroughs and quantization techniques
- Rust systems programming and performance work

## Medium Priority Topics
- SQLite extensions and database internals

## Low Priority Topics
- General programming tutorials

## Not Interested
- Crypto, blockchain and web3
- Celebrity and entertainment news
"""


def _prompt_example_block() -> str:
    """The example context.md embedded in the CLI's bootstrap prompt, read from source."""
    spec = importlib.util.spec_from_file_location("bootstrap_context", _CONTEXT_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    prompt = module.BOOTSTRAP_PROMPT
    start = prompt.index(module.CONTEXT_EXAMPLE_BEGIN) + len(
        module.CONTEXT_EXAMPLE_BEGIN
    )
    return prompt[start : prompt.index(module.CONTEXT_EXAMPLE_END)].strip() + "\n"


def test_required_sections_are_the_three_the_validator_always_demanded() -> None:
    assert REQUIRED_CONTEXT_SECTIONS == (
        "## High Priority Topics",
        "## Medium Priority Topics",
        "## Low Priority Topics",
    )


def test_check_names_a_missing_medium_section() -> None:
    problems, _ = check_context_md(_GOOD.replace("## Medium Priority Topics", ""))

    assert problems == ["missing required section: ## Medium Priority Topics"]


def test_check_reports_a_fence_line_with_its_number() -> None:
    fenced = "```markdown\n" + _GOOD + "```\n"

    problems, _ = check_context_md(fenced)

    assert problems == [
        "code fence on line 1: ```markdown",
        f"code fence on line {fenced.count(chr(10))}: ```",
    ]


def test_check_passes_the_prompts_output_shape_with_its_counts() -> None:
    problems, counts = check_context_md(_prompt_example_block())

    assert problems == []
    assert counts == {
        "## High Priority Topics": 2,
        "## Medium Priority Topics": 2,
        "## Low Priority Topics": 2,
        "## Not Interested": 2,
    }


def test_check_counts_only_bullets_under_each_heading() -> None:
    _, counts = check_context_md(_GOOD)

    assert counts["## High Priority Topics"] == 2
    assert counts["## Medium Priority Topics"] == 1
    assert counts["## Not Interested"] == 2


# The shape the operator's own context.md has: each section split into ### groups, with
# the bullets under the groups. A subheading belongs to its section; only a level-2
# heading starts a new one.
_GROUPED = """# Personal Context

## High Priority Topics

### AI-Powered Security
- LLM-driven vulnerability discovery
- Prompt injection research

### OSINT
- Recon automation

## Medium Priority Topics

### Security Engineering
- Threat modeling frameworks

## Low Priority Topics

### Industry Trends
- Compliance news

## Not Interested

### Basic Security
- Password tips
"""


def test_check_counts_bullets_under_subheadings_in_their_section() -> None:
    problems, counts = check_context_md(_GROUPED)

    assert problems == []
    assert counts == {
        "## High Priority Topics": 3,
        "## Medium Priority Topics": 1,
        "## Low Priority Topics": 1,
        "## Not Interested": 1,
    }


def test_a_new_level_two_heading_ends_the_section() -> None:
    _, counts = check_context_md(
        "## High Priority Topics\n- one\n## Unrelated Notes\n- not a topic\n"
        "## Medium Priority Topics\n## Low Priority Topics\n## Not Interested\n"
    )

    assert counts["## High Priority Topics"] == 1


# --- C5: one walk, equal to the two parsers it replaced -------------------------------


def _regex_topics(context_text: str) -> dict[str, list[str]]:
    """The analyzer's regex parser as it stood before the shared walk: the reference."""
    sections: dict[str, list[str]] = {"high": [], "medium": [], "low": []}
    for key, name in (
        ("high", "High"),
        ("medium", "Medium"),
        ("low", "Low"),
    ):
        match = re.search(
            rf"## {name} Priority Topics\s*\n(.*?)(?=\n## |\Z)",
            context_text,
            re.DOTALL,
        )
        if match:
            for line in match.group(1).split("\n"):
                line = line.strip()
                if line.startswith("- ") and line[2:].strip():
                    sections[key].append(line[2:].strip())
    return sections


def _line_walk_check(content: str) -> tuple[list[str], dict[str, int]]:
    """check_context_md as it stood before the shared walk: the reference."""
    problems = [
        f"missing required section: {section}"
        for section in REQUIRED_CONTEXT_SECTIONS
        if section not in content
    ]
    counts = dict.fromkeys(CONTEXT_COUNTED_SECTIONS, 0)
    current: str | None = None
    for number, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            problems.append(f"code fence on line {number}: {stripped}")
        elif stripped.startswith("#"):
            if len(stripped) - len(stripped.lstrip("#")) <= 2:
                current = stripped if stripped in counts else None
        elif current is not None and stripped.startswith(("- ", "* ")):
            counts[current] += 1
    return problems, counts


_DIRECT_BULLET = (
    "## High Priority Topics\n- directly under the section\n"
    "### Group\n- under a group\n"
    "## Medium Priority Topics\n- medium one\n"
    "## Low Priority Topics\n"
)
_FENCED = "```markdown\n" + _GOOD + "```\n"
_MISSING_LOW = _GOOD.replace("## Low Priority Topics", "")
_FENCE_INSIDE = (
    "## High Priority Topics\n- one\n```\n- inside the fence\n```\n"
    "## Medium Priority Topics\n## Low Priority Topics\n"
)
_MIXED_MARKERS = (
    "## High Priority Topics\n- dash\n* star\n-\n- \n  - indented\n"
    "## Medium Priority Topics\n## Low Priority Topics\n"
)
_HEADING_AFTER_SECTION = (
    "## High Priority Topics\n- before\n# A Title\n- after a one-hash heading\n"
    "## Medium Priority Topics\n- medium\n## Low Priority Topics\n- low\n"
)
_TRIPLE_HASH_HEADING = (
    "### High Priority Topics\n- under a triple-hash heading\n"
    "## Medium Priority Topics\n- medium\n## Low Priority Topics\n"
)
_EMPTY_SECTION_THEN_HEADING = (
    "## High Priority Topics\n## Medium Priority Topics\n- medium\n"
    "## Low Priority Topics\n- low\n"
)
_TEXTS = {
    "heading-after-section": _HEADING_AFTER_SECTION,
    "triple-hash-heading": _TRIPLE_HASH_HEADING,
    "empty-section-then-heading": _EMPTY_SECTION_THEN_HEADING,
    "well-formed": _GOOD,
    "grouped": _GROUPED,
    "bullet-directly-under-section": _DIRECT_BULLET,
    "code-fence": _FENCED,
    "fence-inside-section": _FENCE_INSIDE,
    "missing-required-section": _MISSING_LOW,
    "mixed-markers": _MIXED_MARKERS,
    "empty": "",
}


@pytest.mark.parametrize("text", _TEXTS.values(), ids=_TEXTS.keys())
def test_analyzer_topics_equal_what_the_regex_parser_returned(text: str) -> None:
    assert parse_context(text).topics() == _regex_topics(text)


@pytest.mark.parametrize("text", _TEXTS.values(), ids=_TEXTS.keys())
def test_check_context_md_problems_and_counts_are_unchanged(text: str) -> None:
    assert check_context_md(text) == _line_walk_check(text)


def test_the_analyzer_reads_a_grouped_context_through_the_shared_walk(
    local_pipeline_stub: str, stub_requests: list[dict[str, Any]]
) -> None:
    """Entered through the analyzer's public method, over the local LLM stub: the
    bullets inside ### groups reach the request the stub received."""
    configure_local_services(Path(os.environ["XDG_CONFIG_HOME"]), local_pipeline_stub)

    ContextAnalyzer(LOCAL_LIGHT_SERVICE).analyze_flagged_items(
        [{"title": "t", "summary": "s"}], _GROUPED
    )

    assert len(stub_requests) == 1
    prompt = " ".join(m["content"] for m in stub_requests[0]["messages"])
    assert "LLM-driven vulnerability discovery" in prompt
    assert "Recon automation" in prompt


def test_the_old_per_module_parsers_are_gone() -> None:
    assert not hasattr(ContextAnalyzer, "_parse_context_sections")
    assert importlib.util.find_spec("prismis_daemon.context_auto_updater") is None


_FUZZ_LINES = (
    "## High Priority Topics",
    "## Medium Priority Topics",
    "## Low Priority Topics",
    "## Not Interested",
    "### High Priority Topics",
    "### Group",
    "# Title",
    "## Other",
    "  ## High Priority Topics  ",
    "text ## Low Priority Topics",
    "- bullet",
    "* star",
    "  - indented",
    "-",
    "```",
    "",
    "   ",
    "plain",
)


@pytest.mark.parametrize("seed", range(300))
def test_the_walk_equals_both_replaced_parsers_on_random_texts(seed: int) -> None:
    rng = random.Random(seed)
    separator = rng.choice(["\n", "\r\n"])
    lines = [
        rng.choice(_FUZZ_LINES) + f" {rng.randrange(4)}" * rng.randrange(2)
        for _ in range(rng.randrange(1, 14))
    ]
    text = separator.join(lines) + rng.choice(["", separator])

    assert parse_context(text).topics() == _regex_topics(text), repr(text)
    assert check_context_md(text) == _line_walk_check(text), repr(text)


# ---------------------------------------------------------------------------
# The interest compile (context-interest-questions C4-C6): context.md's counted
# bullets, read by the same walk, become a question set with one call on the compile
# service. `messages_server` plays Anthropic's Messages endpoint; compile_questions,
# call_llm_with_circuit_breaker and llm_client.complete run for real.
# ---------------------------------------------------------------------------

_INTEREST_CONTEXT = """# Context

Prose the compile ignores.

## High Priority Topics
- Local model inference, quantization or tokens per second
- Rust systems programming

## Medium Priority Topics
- SQLite extensions

## Low Priority Topics
- Conference announcements

## Not Interested
- Crypto and web3
"""


def _entry(bullet: str, subject: str, *, false: str | None = None) -> dict[str, str]:
    return {
        "bullet": bullet,
        "question": f"Is the item's main subject {subject}?",
        "true": f"The item is about {subject}.",
        "false": false or "The item's main subject is a different topic.",
    }


# b1 split in two; answered out of bullet order, as a model may.
_FULL_ANSWER = [
    _entry("b2", "Rust systems programming"),
    _entry("b1", "running models locally"),
    _entry("b1", "quantization"),
    _entry("b3", "a SQLite extension"),
    _entry("b5", "crypto"),
    _entry("b4", "a conference announcement"),
]


@pytest.fixture
def compile_service(
    isolated_xdg_env: Path, messages_server: MessagesServer
) -> MessagesServer:
    configure_compile_service(isolated_xdg_env.parent, messages_server.url)
    return messages_server


def _answering(server: MessagesServer, entries: list[dict[str, str]]) -> None:
    server.answer = lambda body: messages_reply(json.dumps({"questions": entries}))


def test_a_compile_keys_tiers_and_sources_every_question_by_code(
    compile_service: MessagesServer,
) -> None:
    """
    C4: with two High bullets, one Medium, one Low and one Not Interested, and an
    answer naming bullet ids with one High bullet split in two, the set has one question
    per answered entry, keyed q1..qn in context.md's bullet order, each carrying its
    bullet's tier and text verbatim; its hash is the same for a context.md differing
    only in prose outside the bullets. The call is Haiku at adaptive thinking, medium
    effort and 16,000 max tokens.
    BREAKS: a tier or bullet the model writes can drift from context.md; a hash over the
    whole file recompiles on every prose edit.
    """
    _answering(compile_service, _FULL_ANSWER)

    compiled = compile_questions(_INTEREST_CONTEXT, LOCAL_COMPILE_SERVICE)

    assert [q.key for q in compiled.questions] == ["q1", "q2", "q3", "q4", "q5", "q6"]
    assert [(q.tier, q.bullet, q.question) for q in compiled.questions] == [
        (
            "high",
            "Local model inference, quantization or tokens per second",
            "Is the item's main subject running models locally?",
        ),
        (
            "high",
            "Local model inference, quantization or tokens per second",
            "Is the item's main subject quantization?",
        ),
        (
            "high",
            "Rust systems programming",
            "Is the item's main subject Rust systems programming?",
        ),
        (
            "medium",
            "SQLite extensions",
            "Is the item's main subject a SQLite extension?",
        ),
        (
            "low",
            "Conference announcements",
            "Is the item's main subject a conference announcement?",
        ),
        ("not_interested", "Crypto and web3", "Is the item's main subject crypto?"),
    ]
    sent = compile_service.requests[0]
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["output_config"] == {"effort": "medium"}
    assert sent["max_tokens"] == 16_000
    assert "b5 [not_interested]: Crypto and web3" in sent["messages"][0]["content"]

    reworded = _INTEREST_CONTEXT.replace(
        "Prose the compile ignores.", "Other prose,\n\n   rewritten."
    ).replace("## Low Priority Topics\n", "## Low Priority Topics\n\nSome notes.\n")
    assert compile_questions(reworded, LOCAL_COMPILE_SERVICE).context_hash == (
        compiled.context_hash
    )
    edited = _INTEREST_CONTEXT.replace("- Crypto and web3", "- Crypto")
    assert context_hash(context_bullets(edited)) != compiled.context_hash


class _NoItems:
    def fetch_content(self, source: dict, **kw: object) -> list:
        return []


def test_a_set_stored_under_the_previous_prompts_identity_is_recompiled_once(
    test_db: Path, isolated_xdg_env: Path, compile_service: MessagesServer
) -> None:
    """
    whole-text-read C6: one context.md, and a set stored under the identity the
    previous compile prompt gave it (the hash of the bullets alone): the orchestrator's
    compile check compiles and stores a new set, whose compile request's system prompt
    carries the rule that two topics are never joined with "or" or "and" in one
    question; a second check finds that set current and compiles nothing.
    BREAKS: a changed compile prompt never reaches the stored set until context.md is
    edited, so the bundled questions it was written to split keep being asked.
    """
    (isolated_xdg_env / "context.md").write_text(_INTEREST_CONTEXT)
    config = Config.from_file()
    storage = Storage(test_db)
    bullets = context_bullets(_INTEREST_CONTEXT)
    bullets_only = hashlib.sha256(
        json.dumps([list(pair) for pair in bullets], ensure_ascii=False).encode()
    ).hexdigest()
    storage.store_interest_set(
        bullets_only,
        [
            {
                "key": f"q{n}",
                "tier": tier,
                "bullet": bullet,
                "question": f"Is the item's main subject {bullet}?",
                "true": f"The item is about {bullet}.",
                "false": "The item's main subject is a different topic.",
            }
            for n, (tier, bullet) in enumerate(bullets, 1)
        ],
    )
    _answering(compile_service, _FULL_ANSWER)
    orchestrator = DaemonOrchestrator(
        storage=storage,
        rss_fetcher=_NoItems(),
        reddit_fetcher=_NoItems(),
        youtube_fetcher=_NoItems(),
        file_fetcher=_NoItems(),
        config=config,
        interest=InterestServices(
            compile_service=LOCAL_COMPILE_SERVICE, ask_service="unused"
        ),
    )

    assert orchestrator.refresh_interest_set() is None

    latest = storage.latest_interest_set()
    assert latest is not None
    assert latest["context_hash"] != bullets_only
    assert latest["context_hash"] == context_hash(bullets)
    assert [q["question"] for q in latest["questions"]][:2] == [
        "Is the item's main subject running models locally?",
        "Is the item's main subject quantization?",
    ]
    [request] = compile_service.requests
    assert (
        'Never join two topics, activities or alternatives with "or" (or "and") in '
        "one question" in request["system"]
    )

    assert orchestrator.refresh_interest_set() is None
    assert len(compile_service.requests) == 1, "a current set is not recompiled"


def test_a_compile_that_leaves_a_bullet_uncovered_is_refused(
    compile_service: MessagesServer,
) -> None:
    """
    C5: an answer that leaves one counted bullet with no question raises a refusal
    naming that bullet, and no set is returned.
    BREAKS: a partial set is stored and that bullet's interest is never asked.
    """
    _answering(compile_service, [e for e in _FULL_ANSWER if e["bullet"] != "b4"])

    with pytest.raises(CompileRefused) as exc_info:
        compile_questions(_INTEREST_CONTEXT, LOCAL_COMPILE_SERVICE)

    assert "b4" in str(exc_info.value)
    assert "Conference announcements" in str(exc_info.value)


def test_a_compile_whose_question_names_a_bullet_id_is_refused(
    compile_service: MessagesServer,
) -> None:
    """
    C6: an answer covering every bullet whose one false criterion says "covered by b3"
    raises a refusal naming that question, and no set is returned.
    BREAKS: Jev never sees the bullet ids, so a criterion pointing at one reads as
    nonsense and skews that question's answers.
    """
    entries = [dict(e) for e in _FULL_ANSWER]
    entries[4] = _entry("b5", "crypto", false="Anything covered by b3.")
    _answering(compile_service, entries)

    with pytest.raises(CompileRefused) as exc_info:
        compile_questions(_INTEREST_CONTEXT, LOCAL_COMPILE_SERVICE)

    message = str(exc_info.value)
    assert "q6" in message and "Is the item's main subject crypto?" in message
    assert "b3" in message


@pytest.mark.parametrize(
    ("answer", "named"),
    [
        (
            lambda body: messages_reply(
                json.dumps({"questions": [*_FULL_ANSWER, _entry("b9", "x")]})
            ),
            "unknown bullet id: 'b9'",
        ),
        (
            lambda body: messages_reply(
                json.dumps(
                    {
                        "questions": [
                            *_FULL_ANSWER[:-1],
                            {**_FULL_ANSWER[-1], "true": " "},
                        ]
                    }
                )
            ),
            "empty 'true'",
        ),
    ],
    ids=["unknown-bullet-id", "empty-field"],
)
def test_a_compile_answer_breaking_a_rule_is_refused_naming_the_rule(
    compile_service: MessagesServer,
    answer: Callable[[dict[str, Any]], MessagesAnswer],
    named: str,
) -> None:
    """
    INVARIANT: an entry naming a bullet id the prompt did not issue and an entry with an
               empty field each refuse the whole compile
    BREAKS: a question tied to no bullet or a blank criterion is stored as part of a
            complete set
    """
    compile_service.answer = answer

    with pytest.raises(CompileRefused, match=re.escape(named)):
        compile_questions(_INTEREST_CONTEXT, LOCAL_COMPILE_SERVICE)


def test_a_compile_cut_at_its_cap_raises_reply_cut_not_a_refusal(
    compile_service: MessagesServer,
) -> None:
    """
    llm-output-cap C11: the compile service answers a whole question list with
    stop_reason "max_tokens": the Messages request carries max_tokens 16000 and
    compile_questions raises ReplyCut naming that cap, not CompileRefused.
    BREAKS: the compile reads the cut itself and refuses it as a bad answer, so a cut
            reads as a malformed reply and its cap and spend go unrecorded.
    """
    compile_service.answer = lambda body: messages_reply(
        json.dumps({"questions": _FULL_ANSWER}), stop_reason="max_tokens"
    )

    with pytest.raises(llm_client.ReplyCut) as cut:
        compile_questions(_INTEREST_CONTEXT, LOCAL_COMPILE_SERVICE)

    assert [r["max_tokens"] for r in compile_service.requests] == [16_000]
    assert cut.value.cap == 16_000
