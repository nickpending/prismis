"""Analysis-dict assembly for the daemon pipeline.

The orchestrator's analyze_and_store_item (which `analyze repair` and refetch also
run) stores every item's title-only keys (build_item_analysis) and, for a YouTube
item, its summary's fields (build_llm_analysis). This module is the one home for
those dicts; the merge with an existing analysis stays with the caller.
"""

from typing import Any

from .readability import (
    CONTENT_BASIS_DISCUSSION,
    is_discussion_basis,
    readability_failure,
)
from .summarizer import ContentSummary


def content_basis(content: str | None) -> str | None:
    """What the readable text of `content` rests on: `"discussion"` when the article
    is absent and only the item's discussion carries prose, else None. The one
    producer -- the summarizer's request and the stored analysis both read it."""
    return CONTENT_BASIS_DISCUSSION if is_discussion_basis(content) else None


def title_only_reason(
    content: str | None,
    fetch_outcome: dict[str, Any] | None,
    substantive: bool | None,
) -> str | None:
    """Why an item is title-only, or None when it is not -- the one producer.

    `content:<rule>` when the readability check fails (prefixed
    `fetch_failed:<detail>; ` when the fetcher's extraction outcome was a failed
    fetch); else `model:not_substantive` when Jev's substantive question judged
    readable content not substantive; else None. An unknown (None) verdict never counts
    as not substantive.
    """
    rule = readability_failure(content)
    if rule is not None:
        reason = f"content:{rule}"
        if isinstance(fetch_outcome, dict) and (
            fetch_outcome.get("outcome") == "fetch_failed"
        ):
            reason = f"fetch_failed:{fetch_outcome.get('detail') or ''}; {reason}"
        return reason
    if substantive is False:
        return "model:not_substantive"
    return None


def build_item_analysis(
    content: str | None,
    fetch_outcome: dict[str, Any] | None,
    substantive: bool | None,
) -> dict[str, Any]:
    """The analysis keys every arriving item is stored with, summarized or not.

    Args:
        content: The item's raw content -- used only to set `title_only`,
            `title_only_reason` (SC-3) and `content_basis`.
        fetch_outcome: The fetcher's `{"outcome", "detail"}` record for the
            extraction it attempted, when it recorded one.
        substantive: The verdict on whether the readable content is substantive:
            Jev's substantive question (interest.substantive_verdict), None when it is
            unknown.

    Returns:
        `title_only`, true when `title_only_reason` yields a reason (gh #80), and
        `title_only_reason` (None when readable and substantive). Records
        `content_basis` = "discussion" when the readable text is the discussion
        only (the article being absent), and no `content_basis` key otherwise.
    """
    reason = title_only_reason(content, fetch_outcome, substantive)
    analysis: dict[str, Any] = {
        "title_only": reason is not None,
        "title_only_reason": reason,
    }
    basis = content_basis(content)
    if basis:
        analysis["content_basis"] = basis
    return analysis


def build_llm_analysis(summary_result: ContentSummary) -> dict[str, Any]:
    """The analysis keys a summarize pass writes: only a YouTube item is summarized.

    Args:
        summary_result: Output of ContentSummarizer.summarize_with_analysis

    Returns:
        The summary's analysis fields, and `content_bounded` when the summarizer read
        a bounded part of the content.
    """
    analysis: dict[str, Any] = {
        "reading_summary": summary_result.reading_summary,
        "alpha_insights": summary_result.alpha_insights,
        "patterns": summary_result.patterns,
        "quotes": summary_result.quotes,
        "tools": summary_result.tools,
        "urls": summary_result.urls,
        "metadata": summary_result.metadata,
    }
    bounded = summary_result.metadata.get("content_bounded")
    if bounded:
        analysis["content_bounded"] = bounded
    return analysis
