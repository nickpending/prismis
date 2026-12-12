"""Daemon orchestration logic, separated from entry point for testability."""

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from rich.console import Console
from rich.markup import escape

from .analysis import build_item_analysis, build_llm_analysis, content_basis
from .config import Config, read_context_text
from .drift import run_drift_check
from .injection_check import InjectionChecker
from .interest import (
    InterestServices,
    compile_questions,
    context_bullets,
    context_hash,
    interest_fields,
    piece_text,
    substantive_verdict,
)
from .kind_classifier import KindClassifier
from .ladder import interest_level, matched_tiers, question_tiers, rank_stories
from .models import ContentItem, FetchedItems
from .observability import log as obs_log
from .readability import is_readable
from .source_health import is_due
from .storage import Storage
from .story import group_pending
from .summarizer import ContentSummarizer, ContentSummary
from .writer import WriterServices, write_stories

if TYPE_CHECKING:
    from .embeddings import Embedder

console = Console()
logger = logging.getLogger(__name__)

# The source types whose items the light service summarizes: a transcript has no
# opening a reader can skim. Every other item is read from its own text until its
# story is written.
SUMMARIZED_SOURCE_TYPES = ("youtube",)


def _utc_now() -> datetime:
    """The system clock, in UTC: the orchestrator's default cycle clock."""
    return datetime.now(UTC)


class DaemonOrchestrator:
    """Orchestrates the fetch-analyze-store pipeline with injected dependencies."""

    def __init__(
        self,
        storage: Storage,
        rss_fetcher,
        reddit_fetcher,
        youtube_fetcher,
        file_fetcher,
        summarizer: ContentSummarizer,
        config: Config,
        console: Console | None = None,
        embedder: "Embedder | None" = None,
        kind_classifier: KindClassifier | None = None,
        clock: Callable[[], datetime] | None = None,
        injection_checker: InjectionChecker | None = None,
        interest: InterestServices | None = None,
        writer: WriterServices | None = None,
    ):
        """Initialize orchestrator with dependencies.

        Args:
            storage: Storage instance for database operations
            rss_fetcher: RSS fetcher instance
            reddit_fetcher: Reddit fetcher instance
            file_fetcher: File fetcher instance
            youtube_fetcher: YouTube fetcher instance
            summarizer: Summarizer of a YouTube item, the one item summarized on
                arrival
            config: Configuration object with all daemon settings
            console: Optional Rich console for output
            embedder: Optional Embedder instance for semantic search (created if not provided)
            kind_classifier: Optional KindClassifier for tagging each item's primary
                kind (gh #77). None disables kind classification.
            clock: Returns the current UTC time; a cycle reads it once, at its start,
                for every backoff and health decision. Defaults to the system clock.
            injection_checker: Optional InjectionChecker storing each item's judgement
                of whether its text addresses an AI reader. None disables the check.
            interest: Optional services of the interest step, which compiles
                context.md into a question set when its bullets change and asks each
                item that set. None disables the step.
            writer: Optional services of story writing (writer.py), which writes
                every story the ladder places on rung 1 or 2 at the end of the cycle.
                None disables it.
        """
        self.storage = storage
        self.rss_fetcher = rss_fetcher
        self.reddit_fetcher = reddit_fetcher
        self.youtube_fetcher = youtube_fetcher
        self.file_fetcher = file_fetcher
        self.summarizer = summarizer
        self.config = config
        self.console = console or Console()
        if embedder is None:
            # Imported here, not at module load: the embedding stack pulls in torch, which
            # costs seconds, and `prismis-daemon --help` must not pay for it (#107).
            from .embeddings import Embedder

            embedder = Embedder()
        self.embedder = embedder
        self.kind_classifier = kind_classifier
        self.injection_checker = injection_checker
        self.interest = interest
        self.writer = writer
        self.clock: Callable[[], datetime] = clock or _utc_now
        # The context.md text the interest compile reads: the startup copy until a cycle
        # re-reads it.
        self.context = config.context

    def refresh_context(self) -> None:
        """Re-read context.md from disk so this cycle compiles from it as it is now.

        A read failure is logged with its traceback and the text read last time stays in
        use; a missing file is the default context, as `Config.from_file` has it. A
        Config with no `context_path` has nothing to re-read.
        """
        if self.config.context_path is None:
            return
        try:
            self.context = read_context_text(self.config.context_path)
        except ValueError:
            logger.exception(
                "Could not re-read context.md; compiling from the text last read"
            )

    def refresh_interest_set(self) -> str | None:
        """Compile and store a new interest question set when context.md's bullets no
        longer match the latest stored set's; return why a compile failed, else None.

        Compiles only on a hash mismatch, so an unchanged context.md costs no call. A
        failed or refused compile stores nothing: the last stored set stays the one
        items are asked, and the next cycle, seeing the same mismatch, retries. Each
        compile, and why it ran or failed, is logged as one `interest.compile` event.
        """
        if self.interest is None:
            return None
        current = context_hash(context_bullets(self.context))
        latest = self.storage.latest_interest_set()
        previous = latest["context_hash"] if latest is not None else None
        if previous == current:
            return None
        try:
            compiled = compile_questions(self.context, self.interest.compile_service)
            self.storage.store_interest_set(compiled.context_hash, compiled.rows())
        except Exception as e:
            reason = str(e) or type(e).__name__
            logger.warning(
                "Interest compile failed; asking the last stored set: %s",
                reason,
                exc_info=True,
            )
            obs_log(
                "interest.compile",
                status="error",
                context_hash=current,
                kept=previous,
                error=reason,
            )
            self.console.print(
                f"[yellow]⚠️  Interest compile failed, keeping the last set: {escape(reason)}[/yellow]"
            )
            return reason
        obs_log(
            "interest.compile",
            status="success",
            context_hash=compiled.context_hash,
            previous=previous,
            questions=len(compiled.questions),
        )
        self.console.print(
            f"🧭 Compiled {len(compiled.questions)} interest questions from context.md"
        )
        return None

    def analyze_and_store_item(
        self,
        item: ContentItem,
        source: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Analyse and store one item; return what was stored.

        The per-item pipeline shared by the fetch loop, refetch and `analyze repair`:
        a YouTube item's light summary, the interest ask, the title-only keys
        (build_item_analysis) read from its substantive answer, merge with fetcher
        metrics, kind classification, the injection check, create_or_update_content,
        embedding. No other item is summarized: the writer (writer.py) writes a story
        once the ladder places it on rung 1 or 2.

        A new item is stored with no priority -- the ladder (ladder.py) ranks its
        story at the end of the cycle -- except a file item, which keeps the 'high'
        its fetcher gave it.

        Kind classification, injection check and interest ask failures never raise
        (INV-002): each is caught here and reported back in the return dict for the
        caller to fold into its own stats, rather than failing the item.

        Args:
            item: ContentItem with content, title, url and any fetcher
                analysis (e.g. metrics) already set.
            source: Source dict with at least "type" and "name".

        Returns:
            None if the item has no content, or its YouTube summary returned nothing
            (nothing was stored, mirroring the fetch loop's own skip). Otherwise a
            dict with content_id, is_new, item_dict, priority, interest_level,
            merged_analysis, kind_classify_failure, injection_check_failure and
            interest_failure (the last three None when nothing failed).
        """
        source_type = source.get("type", "rss")
        if not item.content or not item.content.strip():
            return None

        summary_result: ContentSummary | None = None
        if source_type in SUMMARIZED_SOURCE_TYPES:
            metadata = item.analysis.get("metrics", {}) if item.analysis else {}
            summary_result = self.summarizer.summarize_with_analysis(
                content=item.content,
                title=item.title,
                url=item.url,
                source_type=source_type,
                source_name=source.get("name", ""),
                metadata=metadata,
                content_basis=content_basis(item.content),
            )
            if not summary_result:
                return None
            mode = summary_result.metadata.get("summarization_mode", "standard")
            word_count = summary_result.metadata.get("word_count", 0)
            self.console.print(
                f"       📝 Summarized with [cyan]{escape(str(mode))}[/cyan] mode ({escape(f'{word_count:,}')} words)"
            )
        summary = summary_result.summary if summary_result else None

        # Interest questions, first because a youtube item's lead is its fresh summary
        # and every item's title-only verdict is the substantive answer: the latest
        # stored set asked over the item's title and lead. The one producer of
        # matched_interests. A failed ask stores the item with `interest` recording the
        # failure and no matched_interests, and is returned for the caller to count
        # (INV-002).
        interest: dict[str, Any] = {}
        interest_failure: str | None = None
        stored_set: dict[str, Any] | None = None
        if self.interest is not None:
            stored_set = self.storage.latest_interest_set()
            interest, reason = interest_fields(
                stored_set,
                title=item.title,
                content=item.content,
                source_type=source_type,
                summary=summary,
                service=self.interest.ask_service,
            )
            if reason is not None:
                interest_failure = f"Interest ask failed for '{item.title}': {reason}"
                self.console.print(
                    f"       ⚠️  Interest ask failed: {escape(reason)}",
                    style="yellow",
                )
        answers = (interest.get("interest") or {}).get("answers")

        llm_analysis = build_item_analysis(
            item.content,
            (item.analysis or {}).get("fetch_outcome"),
            substantive_verdict(answers),
        )
        if summary_result is not None:
            llm_analysis.update(build_llm_analysis(summary_result))

        existing_analysis = item.analysis or {}
        merged_analysis = self._merge_analysis(existing_analysis, llm_analysis)
        merged_analysis.update(interest)

        # Kind classification (gh #77). Failure must NEVER raise into the pipeline
        # (INV-002): caught below and returned for the caller to record, while the
        # item still stores, just with no kind key in its analysis. No classifier
        # configured means no call at all (SC-4). Only a YouTube item has a summary;
        # every other item's kind is read from its title, source and opening.
        kind_classify_failure: str | None = None
        if self.kind_classifier:
            try:
                kind_result = self.kind_classifier.classify(
                    title=item.title,
                    source_type=source_type,
                    source_name=source.get("name", ""),
                    summary=summary or "",
                    reading_summary=(
                        summary_result.reading_summary or "" if summary_result else ""
                    ),
                    raw_content=item.content,
                )
                merged_analysis["kind"] = kind_result.kind
                merged_analysis["kind_confidence"] = kind_result.confidence
            except Exception as e:
                kind_classify_failure = (
                    f"Kind classification failed for '{item.title}': {e}"
                )
                logger.warning(kind_classify_failure, exc_info=True)
                self.console.print(
                    f"       ⚠️  Kind classification failed: {e}",
                    style="yellow",
                )
                # Do NOT re-raise — pipeline continues without a kind (INV-002)

        # Injection check, after the kind question: the stored judgement the audio
        # briefing, the context analyzer, the agent handoff and the writer read. It
        # never decides whether or how the item is stored. A failed or malformed check
        # stores no judgement (_merge_analysis never carries one over from older
        # content) and is returned for the caller to record; `prismis-cli analyze
        # injection` retries it.
        injection_check_failure: str | None = None
        if self.injection_checker:
            try:
                merged_analysis["injection"] = self.injection_checker.check(
                    title=item.title,
                    source_type=source_type,
                    source_name=source.get("name", ""),
                    content=item.content,
                )
            except Exception as e:
                injection_check_failure = (
                    f"Injection check failed for '{item.title}': {e}"
                )
                logger.warning(injection_check_failure, exc_info=True)
                self.console.print(
                    f"       ⚠️  Injection check failed: {escape(str(e))}",
                    style="yellow",
                )
                # Do NOT re-raise — the item stores without a judgement (INV-002)

        item_dict = item.to_dict()
        # File sources always HIGH priority (user explicitly added); the ladder sets
        # every other item's priority from its story's rung.
        priority = item.priority if source_type == "file" and item.priority else None
        level = (
            interest_level(matched_tiers(answers, question_tiers(stored_set)))
            if isinstance(answers, dict)
            else None
        )
        item_dict.update(
            {
                "summary": summary,
                "analysis": merged_analysis,
                "priority": priority,
            }
        )

        content_id, is_new = self.storage.create_or_update_content(item_dict)

        # Generate and store embedding for semantic search, over a YouTube item's
        # summary and every other item's content; the writer rebuilds a written lead's
        # from its composite.
        try:
            embedding = self.embedder.generate_embedding(
                text=summary or item.content,
                title=item.title,
            )
            self.storage.add_embedding(content_id, embedding)
            self.console.print(
                f"       🔗 Indexed for semantic search ({len(embedding)} dims)"
            )
        except Exception as embed_error:
            # Log embedding failure but don't block content storage
            logger.warning(
                f"Failed to generate embedding for {content_id}: {embed_error}",
                exc_info=True,
            )
            self.console.print("       ⚠️  Embedding generation failed", style="yellow")

        # The row's search pieces, rebuilt from its current text on every store, so a
        # refetched row is searchable only by what it now says.
        self._store_pieces(content_id, item.content, source_type, item.title)

        return {
            "content_id": content_id,
            "is_new": is_new,
            "item_dict": item_dict,
            "priority": priority,
            "interest_level": level,
            "merged_analysis": merged_analysis,
            "kind_classify_failure": kind_classify_failure,
            "injection_check_failure": injection_check_failure,
            "interest_failure": interest_failure,
        }

    def _store_pieces(
        self, content_id: str, content: str | None, source_type: str, title: str
    ) -> bool:
        """Cut a stored row's text (`piece_text`) into search pieces and replace the
        row's pieces with them; return whether they were stored.

        Best effort, as the row vector is: a failure is logged with the content id and
        the row is left without pieces -- any of its old text's are deleted -- where
        the embedding backfill and `prismis-cli embeddings generate` find it. Never
        raises.
        """
        try:
            vectors = self.embedder.embed_pieces(
                piece_text(content, source_type, title)
            )
            self.storage.replace_pieces(content_id, vectors)
        except Exception as e:
            logger.warning(
                "Failed to store search pieces for %s: %s", content_id, e, exc_info=True
            )
            self.console.print(
                f"       ⚠️  Search pieces failed for {escape(content_id)}",
                style="yellow",
            )
            try:
                self.storage.replace_pieces(content_id, [])
            except Exception:
                logger.warning(
                    "Failed to delete the old search pieces of %s",
                    content_id,
                    exc_info=True,
                )
            return False
        return True

    def fetch_source_content(
        self,
        source: dict[str, Any],
        force_refetch: bool = False,
    ) -> dict[str, Any]:
        """Fetch and process content from a single source with deduplication.

        Implements two-path deduplication:
        - Normal operation: Check existing external_ids, only process new items
        - Force refetch: Process all of this source's own items, updating
          existing metadata

        Either path skips an item whose row another source, or no source, owns.

        Args:
            source: Source dict with id, url, name, type
            force_refetch: If True, process every item this source owns or no
                source has stored, whether or not it is already stored

        Returns:
            Dict with processing stats: items_fetched, items_processed, items_new, items_updated
        """
        stats: dict[str, Any] = {
            "items_fetched": 0,
            "items_processed": 0,
            "items_new": 0,
            "items_updated": 0,
            "errors": [],
            "fetch_error": None,  # Set when the source itself failed, not one item
            # What the source served before the pipeline's filters (FetchedItems);
            # None when the fetcher could not say.
            "served": None,
            "newest_entry_at": None,
            # Items stored without a kind because the classifier call itself failed;
            # kept out of "errors", which counts pipeline failures (INV-002).
            "kind_classify_failures": [],
            # Items stored without an injection judgement because the check failed or
            # was answered malformed; kept out of "errors" for the same reason.
            "injection_check_failures": [],
            # Items stored with a failed interest ask recorded in analysis.interest;
            # kept out of "errors" for the same reason.
            "interest_failures": [],
        }

        try:
            # Step 1: Select the appropriate fetcher based on source type
            source_type = source.get("type", "rss")
            if source_type == "reddit":
                fetcher = self.reddit_fetcher
            elif source_type == "youtube":
                fetcher = self.youtube_fetcher
            elif source_type == "file":
                fetcher = self.file_fetcher
            else:
                fetcher = self.rss_fetcher

            # Step 2: Fetch all items from source using the appropriate fetcher.
            # existing_ids is this source's own stored external_ids; the own
            # part of known_readable_ids is the subset of them stored settled
            # (title_only false or absent, or a `model:` title-only reason,
            # SC-4) -- file sources keep the two own parts equal, since their
            # external_id embeds the content hash and can't distinguish a
            # title-only retry from a new item the way the other three
            # fetchers' stable external_ids can.
            #
            # elsewhere_ids is every external_id whose row another source, or
            # no source, owns. external_id is the one key storage writes under,
            # so every skip set below includes them: this source neither
            # extracts, analyses nor rewrites a row it does not own (#118).
            #
            # force_refetch means every item of this source's own is
            # re-extracted AND re-analysed (its own long-standing meaning
            # here, "then" clause of SC-4): the fetcher is handed only
            # elsewhere_ids, none of the source's own ids, so none of the
            # three skip paths (RSS's trafilatura fetch, Reddit's
            # article-fetch-and-comment-read, YouTube's transcript download)
            # substitute a placeholder for an item of its own already stored
            # readably. Without this, forcing a refetch of a healthy source
            # silently degrades every already-readable item back to
            # title_only=true.
            existing_ids = self.storage.get_existing_external_ids(source["id"])
            elsewhere_ids = self.storage.get_external_ids_stored_elsewhere(source["id"])
            if source_type == "file":
                all_items = fetcher.fetch_content(source)
                known_readable_ids = existing_ids | elsewhere_ids
            elif force_refetch:
                known_readable_ids = elsewhere_ids
                all_items = fetcher.fetch_content(
                    source, known_readable_ids=known_readable_ids
                )
            else:
                known_readable_ids = (
                    self.storage.get_readable_external_ids(source["id"]) | elsewhere_ids
                )
                all_items = fetcher.fetch_content(
                    source, known_readable_ids=known_readable_ids
                )
            stats["items_fetched"] = len(all_items)
            if isinstance(all_items, FetchedItems):
                stats["served"] = all_items.served
                stats["newest_entry_at"] = all_items.newest_entry_at

            if not all_items:
                self.console.print(
                    f"  📭 No items found for {source['name'] or source['url']}"
                )
                return stats

            self.console.print(
                f"  📰 Fetched {len(all_items)} items from {source['name'] or source['url']}"
            )

            # Step 2: Apply deduplication filtering. Only items in
            # known_readable_ids are dropped here -- a stored title-only item of
            # this source's own stays in items_to_process so its fresh content
            # gets a chance to become readable (SC-4). Under force_refetch that
            # set holds only other owners' ids, so every item of this source's
            # own is still processed.
            items_to_process = [
                item for item in all_items if item.external_id not in known_readable_ids
            ]

            filtered_count = len(all_items) - len(items_to_process)
            if force_refetch:
                self.console.print(
                    f"  🔄 Force refetch: skipping {filtered_count} items stored by other sources, processing {len(items_to_process)}"
                )
            elif filtered_count > 0:
                self.console.print(
                    f"  ⏭️  Skipping {filtered_count} existing items, processing {len(items_to_process)} new"
                )
            else:
                self.console.print(f"  🆕 All {len(items_to_process)} items are new")

            stats["items_processed"] = len(items_to_process)

            # Step 3: Analyze and store items that need processing
            for i, item in enumerate(items_to_process, 1):
                # A title-only item retried this cycle whose fresh content is
                # still not readable is left alone rather than re-analysed
                # (SC-4) -- nothing changed, so re-running the LLM pass would
                # only spend money to store the same title_only=true result.
                # force_refetch bypasses this too: it processes every item of
                # this source's own.
                if (
                    not force_refetch
                    and item.external_id in existing_ids
                    and item.external_id not in known_readable_ids
                    and not is_readable(item.content)
                ):
                    self.console.print(
                        f"    ⏭️  [{i}/{len(items_to_process)}] Still not readable, skipping: {item.title[:60]}"
                    )
                    continue

                self.console.print(
                    f"    🔍 [{i}/{len(items_to_process)}] Analyzing: {item.title[:60]}..."
                )
                try:
                    # Step 3a: Check if we should skip LLM analysis for file sources
                    skip_llm_analysis = False
                    if source.get("type") == "file":
                        # For file sources, skip analysis if content is too large (baseline fetch)
                        # Analyze diffs (which start with "---" or are smaller)
                        content_size = len(item.content) if item.content else 0
                        is_diff = item.content and item.content.startswith("---")

                        if content_size > 50000 and not is_diff:
                            skip_llm_analysis = True
                            self.console.print(
                                f"       ⏭️  Skipping LLM analysis (baseline file: {content_size:,} bytes)"
                            )

                    # Step 3b: Summarize and extract insights (unless skipped)
                    if skip_llm_analysis:
                        # Store without LLM analysis - just baseline content
                        # Default file sources to HIGH priority (user explicitly added, wants updates)
                        existing_analysis = item.analysis or {}
                        item_dict = item.to_dict()
                        item_dict.update(
                            {
                                "summary": None,
                                "analysis": existing_analysis,
                                "priority": "high",
                            }
                        )

                        # Store baseline and skip to next item
                        content_id, is_new = self.storage.create_or_update_content(
                            item_dict
                        )

                        # Generate embedding even for baseline (for future search)
                        try:
                            if self.embedder and item.content:
                                embedding = self.embedder.generate_embedding(
                                    item.content
                                )
                                self.storage.add_embedding(content_id, embedding)
                                self.console.print(
                                    f"       🔗 Indexed for semantic search ({self.embedder.get_dimension()} dims)"
                                )
                        except Exception as e:
                            logger.warning(
                                f"Failed to generate embedding for {item.title}: {e}",
                                exc_info=True,
                            )
                        self._store_pieces(
                            content_id, item.content, source_type, item.title
                        )

                        if is_new:
                            stats["items_new"] += 1
                        continue

                    # Steps 3b-3f: a YouTube item's summary, the interest ask,
                    # the analysis build, merge with fetcher metrics, kind
                    # classification, storage and embedding all live in one
                    # method shared with refetch (SC-1).
                    result = self.analyze_and_store_item(item, source)
                    if result is None:
                        # Skip an item with no content, or a failed summary
                        continue

                    if result["kind_classify_failure"]:
                        stats["kind_classify_failures"].append(
                            result["kind_classify_failure"]
                        )
                    if result["injection_check_failure"]:
                        stats["injection_check_failures"].append(
                            result["injection_check_failure"]
                        )
                    if result["interest_failure"]:
                        stats["interest_failures"].append(result["interest_failure"])

                    is_new = result["is_new"]

                    if is_new:
                        stats["items_new"] += 1
                    else:
                        stats["items_updated"] += 1

                    # Show the item's own interest level; its story's rung, and so
                    # its priority, comes from the ladder at the end of the cycle.
                    level_emoji = {
                        "high": "🔴",
                        "medium": "🟡",
                        "low": "⚪",
                        None: "⚫",  # Black dot for no interest matched
                    }
                    action = "NEW" if is_new else "UPDATED"
                    level_val = result["priority"] or result["interest_level"]
                    level_display = level_val.upper() if level_val else "NO MATCH"
                    self.console.print(
                        f"       {level_emoji.get(level_val, '❓')} {action}: {level_display}"
                    )

                except Exception as e:
                    # Per-item boundary: one item's failure never stops the source.
                    error_msg = f"Failed to analyze item '{item.title}': {e}"
                    logger.exception(error_msg)
                    self.console.print(f"    [red]{escape(str(error_msg))}[/red]")
                    stats["errors"].append(error_msg)

            return stats

        except Exception as e:
            # Per-source fetch boundary: one source's failure never stops the cycle.
            error_msg = f"Failed to fetch from {source['url']}: {e}"
            logger.exception(error_msg)
            self.console.print(f"  [red]{escape(str(error_msg))}[/red]")
            stats["errors"].append(error_msg)
            stats["fetch_error"] = str(e)
            return stats

    def run_once(self, force_refetch: bool = False) -> dict:
        """Run one fetch-analyze-store cycle with deduplication.

        Args:
            force_refetch: If True, each source processes all of its own items
                whether or not they are already stored

        Returns:
            Dict with stats: total_items, total_analyzed, total_new, total_updated, errors
        """
        start_time = time.time()
        # Every backoff and health decision of this cycle reads this one instant.
        cycle_start = self.clock()
        fetch_interval = self.config.fetch_interval

        stats: dict[str, Any] = {
            "total_items": 0,
            "total_analyzed": 0,
            "total_new": 0,
            "total_updated": 0,
            "errors": [],
            "kind_classify_failures": [],
            "injection_check_failures": [],
            "interest_failures": [],
            # Why this cycle's interest compile failed, None when it ran clean or
            # did not need to run.
            "interest_compile_failure": None,
            # The story grouping pass: rows it joined to a story, rows it made the
            # lead of a story of their own, rows it left pending by reason, and why
            # the pass itself failed (None when it ran).
            "stories_joined": 0,
            "stories_started": 0,
            "stories_pending": {},
            "story_group_failure": None,
            # The ladder pass: the stories it ranked, and why the pass itself failed
            # (None when it ran).
            "stories_ranked": 0,
            "ladder_failure": None,
            # Stories the writer wrote or rewrote this cycle, the failures it left for
            # the next cycle (one line per story), and why the pass itself failed.
            "stories_written": 0,
            "stories_write_failed": [],
            "story_write_failure": None,
        }

        # Score this cycle against context.md as it is on disk now, and ask its items
        # the question set compiled from its bullets.
        self.refresh_context()
        stats["interest_compile_failure"] = self.refresh_interest_set()

        # Get active sources
        self.console.print("📡 Getting active sources...")
        sources = self.storage.get_active_sources()

        # Log cycle start
        obs_log("daemon.cycle.start", sources=len(sources), force_refetch=force_refetch)

        if not sources:
            self.console.print(
                "[yellow]No active sources found. Add sources with prismis-cli.[/yellow]"
            )
            return stats

        self.console.print(f"Found {len(sources)} active source(s)")

        # Process each source with deduplication
        for source_num, source in enumerate(sources, 1):
            label = source["name"] or source["url"]
            next_fetch_at = source.get("next_fetch_at")
            if not is_due(next_fetch_at, cycle_start, fetch_interval):
                # The retry decision is recorded where it is made: an unattended
                # cycle that does not fetch a source leaves why, and until when.
                obs_log(
                    "source.backoff",
                    source_id=source["id"],
                    error_count=source["error_count"],
                    next_fetch_at=next_fetch_at,
                    cycle_start=cycle_start.isoformat(),
                )
                logger.info(
                    "Skipping source %s: backing off after %s failures, next due %s",
                    source["id"],
                    source["error_count"],
                    next_fetch_at,
                )
                self.console.print(
                    f"\n[dim]Skipping source {escape(str(source_num))}/{escape(str(len(sources)))}: {escape(str(label))} (backing off after {escape(str(source['error_count']))} failures, next due {escape(str(next_fetch_at))})[/dim]"
                )
                continue

            self.console.print(
                f"\n[bold cyan]Processing source {escape(str(source_num))}/{escape(str(len(sources)))}: {escape(str(label))}[/bold cyan]"
            )

            try:
                # Use the new fetch_source_content method with deduplication
                source_stats = self.fetch_source_content(source, force_refetch)

                # Aggregate stats
                stats["total_items"] += source_stats["items_fetched"]
                stats["total_analyzed"] += source_stats["items_processed"]
                stats["total_new"] += source_stats["items_new"]
                stats["total_updated"] += source_stats["items_updated"]
                stats["errors"].extend(source_stats["errors"])
                stats["kind_classify_failures"].extend(
                    source_stats["kind_classify_failures"]
                )
                stats["injection_check_failures"].extend(
                    source_stats["injection_check_failures"]
                )
                stats["interest_failures"].extend(source_stats["interest_failures"])

                # fetch_source_content reports a failed fetch in its stats rather than
                # raising, so the except below never sees it (#75).
                if source_stats["fetch_error"] is not None:
                    self.storage.record_fetch_failure(
                        source["id"],
                        source_stats["fetch_error"],
                        cycle_start,
                        fetch_interval,
                    )
                else:
                    self.storage.record_fetch_success(
                        source["id"],
                        source_stats["served"],
                        source_stats["newest_entry_at"],
                        cycle_start,
                    )

            except Exception as e:
                # Per-source boundary: one source's failure never stops the cycle.
                error_msg = f"Failed to process source {source['url']}: {e}"
                logger.exception(error_msg)
                self.console.print(f"  [red]{escape(str(error_msg))}[/red]")
                stats["errors"].append(error_msg)
                self.storage.record_fetch_failure(
                    source["id"], str(e), cycle_start, fetch_interval
                )

        # Summary with enhanced stats
        self.console.print("\n[bold green]✅ Processing complete[/bold green]")
        self.console.print(f"📊 Total items fetched: {stats['total_items']}")
        self.console.print(f"🧠 Total items analyzed: {stats['total_analyzed']}")
        self.console.print(f"🆕 New items: {stats['total_new']}")
        self.console.print(f"🔄 Updated items: {stats['total_updated']}")

        if force_refetch:
            self.console.print("🔄 Force refetch was enabled")

        # Every source is fetched: place this cycle's new rows in stories, then rank
        # every open story, before the drift check counts the ranked stories.
        self._group_stories(stats)
        self._rank_stories(stats)
        self._write_stories(stats)
        self._record_drift_check()
        self._record_source_health(cycle_start)

        # Log cycle complete
        duration_ms = int((time.time() - start_time) * 1000)
        obs_log(
            "daemon.cycle.complete",
            duration_ms=duration_ms,
            items_fetched=stats["total_items"],
            items_new=stats["total_new"],
            items_updated=stats["total_updated"],
            errors=len(stats["errors"]),
            kind_classify_failures=len(stats["kind_classify_failures"]),
            injection_check_failures=len(stats["injection_check_failures"]),
            interest_failures=len(stats["interest_failures"]),
            interest_compile_failure=stats["interest_compile_failure"],
            stories_joined=stats["stories_joined"],
            stories_started=stats["stories_started"],
            stories_pending=stats["stories_pending"],
            story_group_failure=stats["story_group_failure"],
            stories_ranked=stats["stories_ranked"],
            ladder_failure=stats["ladder_failure"],
            stories_written=stats["stories_written"],
            stories_write_failed=len(stats["stories_write_failed"]),
            story_write_failure=stats["story_write_failure"],
        )

        return stats

    def _group_stories(self, stats: dict[str, Any]) -> None:
        """Run the story grouping pass over every pending row and add its counts to
        this cycle's `stats`.

        Cycle boundary: a failure of the pass is logged with its traceback and recorded
        as stats["story_group_failure"]; the rows it did not place stay pending for the
        next cycle, and the cycle that already fetched and scored its items goes on.
        """
        try:
            counts = group_pending(
                self.storage,
                self.embedder,
                self.config.llm_kind_service,
                now=self.clock(),
            )
        except Exception as e:
            logger.exception("Story grouping pass failed")
            stats["story_group_failure"] = str(e)
            return
        stats["stories_joined"] += counts.joined
        stats["stories_started"] += counts.started
        stats["stories_pending"] = counts.pending
        self.console.print(
            f"🧵 Stories: {counts.joined} joined, {counts.started} started, "
            f"{sum(counts.pending.values())} pending"
        )

    def _rank_stories(self, stats: dict[str, Any]) -> None:
        """Run the ladder pass over every open story and add its count to this cycle's
        `stats`.

        Cycle boundary: a failure of the pass is logged with its traceback and recorded
        as stats["ladder_failure"]; every story keeps the rung it had, and the cycle
        goes on to its drift check.
        """
        try:
            counts = rank_stories(self.storage, now=self.clock())
        except Exception as e:
            logger.exception("Ladder pass failed")
            stats["ladder_failure"] = str(e)
            return
        stats["stories_ranked"] = counts.ranked
        rungs = ", ".join(f"{n} on rung {r}" for r, n in sorted(counts.rungs.items()))
        self.console.print(
            f"🪜 Ladder: {counts.ranked} stories ranked ({rungs or 'none'})"
        )

    def _write_stories(self, stats: dict[str, Any]) -> None:
        """Run the story-writing pass (writer.py) over every story with writer work
        and add its counts to this cycle's `stats`.

        Cycle boundary: a story whose write fails is left for the next cycle and
        listed in stats["stories_write_failed"]; a failure of the pass itself is
        logged with its traceback and recorded as stats["story_write_failure"].
        """
        if self.writer is None:
            return
        try:
            report = write_stories(
                self.storage, self.clock(), services=self.writer, embedder=self.embedder
            )
        except Exception as e:
            logger.exception("Story writing pass failed")
            stats["story_write_failure"] = str(e)
            return
        stats["stories_written"] = len(report.written)
        stats["stories_write_failed"].extend(report.failed)
        self.console.print(
            f"✍️  Stories: {len(report.written)} written, {len(report.failed)} failed "
            f"(${report.cost_usd:.4f})"
        )

    def _record_drift_check(self) -> None:
        """Run, store and log this cycle's drift check; say so when it flags.

        Cycle boundary: a failure of the check is logged with its traceback and never
        fails the cycle that already fetched and scored its items.
        """
        try:
            check = run_drift_check(self.storage, self.config.drift_threshold)
            if check.flagged:
                # A flag carried through a window too thin to judge has no share.
                measured = (
                    "too few stories to measure"
                    if check.share is None
                    else f"{check.share:.0%} of the last 24 hours' new stories were folded away"
                )
                usual = "?" if check.baseline is None else f"{check.baseline:.0%}"
                self.console.print(
                    f"[bold yellow]⚠ Drift: {escape(str(measured))}, usual is {escape(str(usual))}[/bold yellow]"
                )
        except Exception:
            logger.exception("Drift check failed")

    def _record_source_health(self, cycle_start: datetime) -> None:
        """Classify every active source, store each change, and say what changed.

        Cycle boundary: a failure is logged with its traceback and never fails the cycle
        that already fetched and scored its items.
        """
        try:
            changes = self.storage.record_health(
                cycle_start, self.config.fetch_interval
            )
            for source_id, old, new in changes:
                self.console.print(
                    f"[yellow]Source {escape(str(source_id))}: health {escape(str(old or 'unclassified'))} -> {escape(str(new or 'unclassified'))}[/yellow]"
                )
        except Exception:
            logger.exception("Source health classification failed")

    def _merge_analysis(self, existing_analysis: dict, llm_analysis: dict) -> dict:
        """Merge existing fetcher analysis with new LLM analysis.

        Args:
            existing_analysis: Original analysis from fetcher (may contain metrics)
            llm_analysis: New analysis data from LLM processing

        Returns:
            Merged analysis dict preserving fetcher metrics while adding LLM data
        """
        # Start with LLM analysis as base
        merged = llm_analysis.copy()

        # Preserve important fetcher data if present
        if existing_analysis:
            # Preserve metrics from Reddit/YouTube fetchers
            if "metrics" in existing_analysis:
                merged["metrics"] = existing_analysis["metrics"]
                logger.debug("Preserved fetcher metrics in analysis")

            # Preserve any other fetcher-specific data. `content_basis` is not the
            # fetcher's: a fresh analysis without it means the article is now present,
            # so a stored one must not survive. Nor is `injection`: a judgement is about
            # the content it was made on, and this analysis is of the content now. Nor
            # are `interest` and `matched_interests`, the interest step's answers about
            # that content: a failed or skipped ask must not leave older ones standing.
            for key, value in existing_analysis.items():
                if key not in merged and key not in (
                    "metrics",
                    "content_basis",
                    "injection",
                    "interest",
                    "matched_interests",
                    # Retired by the removal of vote learning: nothing writes it any more.
                    "preference_influenced",
                ):
                    merged[key] = value
                    logger.debug(f"Preserved existing analysis field: {key}")

        return merged

    def run_archival_policy(self) -> dict:
        """Run archival policy based on config.

        Returns:
            Dict with stats: archived_count
        """
        if not self.config.archival_enabled:
            return {"archived_count": 0}

        # Build archival config from settings
        archival_config = {
            "high_read": self.config.archival_high_read,
            "medium_unread": self.config.archival_medium_unread,
            "medium_read": self.config.archival_medium_read,
            "low_unread": self.config.archival_low_unread,
            "low_read": self.config.archival_low_read,
        }

        # A storage failure raises: the scheduler logs the job exception with its
        # traceback, where a zero count would read as "nothing to archive".
        count = self.storage.archive_old_content(archival_config)

        if count > 0:
            self.console.print(
                f"[cyan]📦 Auto-archival: {escape(str(count))} items archived[/cyan]"
            )

        return {"archived_count": count}

    def backfill_embeddings(self, limit: int = 50) -> dict:
        """Generate row vectors and search pieces for rows without them (stragglers
        from failures, and rows stored before pieces existed).

        Up to `limit` rows without a row vector get one, then up to `limit` rows
        without a search piece get their pieces (`_store_pieces`). Each item's failure
        is logged with its traceback, counted, and the loop continues.

        Args:
            limit: Maximum rows to process per kind of vector per run (default 50)

        Returns:
            Dict with stats: processed and failed (row vectors stored and failed),
            pieced and piece_failed (rows whose pieces were stored and failed)
        """
        # A storage failure raises: the scheduler logs the job exception with its
        # traceback, where a zero count would read as "nothing to backfill".
        batch = self.storage.get_content_without_embeddings(limit=limit)

        processed = 0
        failed = 0

        for item in batch:
            try:
                # Generate embedding from summary or content
                text = item["summary"] or item["content"] or item["title"]
                embedding = self.embedder.generate_embedding(
                    text=text, title=item["title"]
                )

                if embedding:
                    self.storage.add_embedding(
                        content_id=item["id"], embedding=embedding
                    )
                    processed += 1
                else:
                    failed += 1

            except Exception as e:
                # Per-item boundary: one item's embedding failure counts as failed
                # and the loop continues.
                logger.warning(
                    f"Failed embedding for '{item['title']}': {e}", exc_info=True
                )
                self.console.print(
                    f"[yellow]⚠ Failed embedding for '{escape(str(item['title']))}': {escape(str(e))}[/yellow]"
                )
                failed += 1

        pieced = 0
        piece_failed = 0
        for item in self.storage.get_content_without_pieces(limit=limit):
            if self._store_pieces(
                item["id"], item["content"], item["source_type"] or "", item["title"]
            ):
                pieced += 1
            else:
                piece_failed += 1

        return {
            "processed": processed,
            "failed": failed,
            "pieced": pieced,
            "piece_failed": piece_failed,
        }
