"""REST API server for Prismis daemon."""

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import AsyncGenerator, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from rich.console import Console
from rich.markup import escape

from . import __version__, breaker_wording
from .api_errors import (
    APIError,
    NotFoundError,
    ServerError,
    ServiceUnavailableError,
    ValidationError,
)
from .api_models import (
    APIResponse,
    AudioBriefingResponse,
    ContentItemModel,
    ContentResponse,
    ContentResponseData,
    ContentUpdateRequest,
    SourceRecord,
    SourceRequest,
    SourceResponse,
    SourceStandingRequest,
    SourceUpdateRequest,
    StoryMemberModel,
)
from .audio import AudioScriptGenerator, LspeakTTSEngine
from .auth import verify_api_key
from .circuit_breaker import CircuitState, get_circuit_breaker
from .config import Config
from .context_analyzer import ContextAnalyzer
from .interest import substantive_row
from .kind_classifier import KINDS
from .layout import layout
from .observability import log as obs_log
from .publisher import item_label
from .reports import ReportGenerator
from .storage import ContentListFilters, Storage
from .validator import SourceValidator
from .writer import WriteReport, WriterServices, write_stories

console = Console()
logger = logging.getLogger(__name__)

# Per-content_id lock registry for POST /api/entries/{id}/extract.
# Follows the module-level keyed-registry pattern of the `_breakers` registry and
# the `get_circuit_breaker` helper in circuit_breaker.py.
# INV-EXTRACT-RACE-1: at most one in-flight story write per content_id.
_extract_locks: dict[str, asyncio.Lock] = {}


def _embed_text(text: str, title: str = "") -> list[float]:
    """Construct an Embedder and embed `text`; blocking, so call via asyncio.to_thread.

    Construction lives here so the model load happens on the worker thread too, and the
    import lives here so loading this module never pulls in torch (#107).
    """
    from .embeddings import Embedder

    return Embedder().generate_embedding(text=text, title=title)


def _get_extract_lock(content_id: str) -> asyncio.Lock:
    """Return the asyncio.Lock for the extract critical section of `content_id`,
    the story lead the handler keys it on.

    Lazily creates the lock on first call. The extract_entry handler holds
    this lock across the idempotency check, LLM call, and write-back to
    prevent concurrent first-extract POSTs from double-billing
    (INV-EXTRACT-RACE-1).
    """
    if content_id not in _extract_locks:
        _extract_locks[content_id] = asyncio.Lock()
    return _extract_locks[content_id]


app = FastAPI(
    title="Prismis API",
    description="REST API for managing content sources",
    version="1.0.0",
)


def _server_error(message: str, exc: Exception) -> ServerError:
    """Log an unexpected failure's detail and return a 500 that carries none of it.

    Exception text can hold a credential, a filesystem path or a query (gh #76), so it
    goes to the observability log and never into a response body.
    """
    obs_log("api.error", message=message, error=str(exc), error_type=type(exc).__name__)
    return ServerError(f"{message}. Check the daemon log for detail.")


@app.middleware("http")
async def log_requests(request: Request, call_next) -> Response:
    """Log API requests in same style as daemon output."""
    # Skip static files and health checks
    if request.url.path.startswith("/assets/") or request.url.path == "/health":
        return await call_next(request)

    # Log API requests
    if request.url.path.startswith("/api/"):
        start_time = time.time()
        response = await call_next(request)
        duration = (time.time() - start_time) * 1000

        client_ip = request.client.host if request.client else "unknown"

        # List handlers put the number of items they send on request state; the
        # middleware never reads the response body. Absent means no count.
        item_count: int | None = getattr(request.state, "item_count", None)
        count_info = f" [{item_count} items]" if item_count is not None else ""

        # Include query parameters for debugging
        query_str = f"?{request.url.query}" if request.url.query else ""
        console.print(
            f"[dim]   📡 API: {escape(str(request.method))} {escape(str(request.url.path))}{escape(str(query_str))} from {escape(str(client_ip))} → {escape(str(response.status_code))}{escape(str(count_info))} ({escape(f'{duration:.0f}')}ms)[/dim]"
        )

        # Log to observability system
        obs_log(
            "api.request",
            method=request.method,
            path=request.url.path,
            query=request.url.query if request.url.query else None,
            client_ip=client_ip,
            status_code=response.status_code,
            duration_ms=int(duration),
            item_count=item_count,
        )

        return response

    return await call_next(request)


@app.exception_handler(APIError)
async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
    """Handle our custom APIError exceptions with consistent format.

    Formats errors as: {"success": false, "message": "...", "data": null|<dict>}.
    When the raising error attaches structured `data` (e.g. ServiceUnavailableError
    with a `reason` code), it is preserved so clients can branch on it without
    parsing the human-readable message.
    """
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "message": exc.message,
            "data": getattr(exc, "data", None),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Handle FastAPI validation errors with consistent format.

    Converts FastAPI's default {"detail": [...]} format to our standard
    {"success": false, "message": "...", "data": null} format.
    """
    # Extract first error for simple message
    first_error = exc.errors()[0]
    field = " -> ".join(str(loc) for loc in first_error["loc"])

    return JSONResponse(
        status_code=422,
        content={
            "success": False,
            "message": f"Validation error in {field}: {first_error['msg']}",
            "data": None,
        },
    )


# Dependency injection for Storage with proper cleanup
async def get_storage() -> AsyncGenerator[Storage, None]:
    """Dependency injection for Storage instances with cleanup.

    Uses FastAPI's yield dependency pattern to ensure database
    connections are properly closed after each request.
    """
    storage = Storage()
    try:
        yield storage
    finally:
        storage.close()


# Dependency injection for Config
async def get_config() -> Config:
    """Dependency injection for Config instances.

    Loads configuration from standard location.
    Config is stateless so no cleanup needed.
    """
    return Config.from_file()


# Dependency injection for SourceValidator
async def get_validator() -> SourceValidator:
    """Dependency injection for SourceValidator instances.

    A config that will not load degrades only the path that needs it. FastAPI resolves
    dependencies before the handler body runs and this module registers handlers for
    APIError and RequestValidationError only, so a load failure escaping here would
    leave as a bare non-JSON 500 and break the envelope the TUI and CLI parse — for rss,
    youtube and file sources that never needed a config, and for renames that never
    validate anything. Passing None instead lets the reddit path say what is actually
    wrong.
    """
    try:
        config = Config.from_file()
    except (ValueError, OSError):
        logger.warning("Config did not load for the source validator", exc_info=True)
        config = None
    return SourceValidator(config)


# The validators bound their own network calls at SourceValidator.timeout, but httpx
# applies that budget per connect/read/write phase, so a stalled peer can hold the
# worker thread well past it. This outer bound is what keeps one slow source from
# holding an API request open; it fires only when a validator overruns its own budget.
#
# It MUST stay strictly below every client's own budget, with room to spare. Both
# clients currently allow 30 seconds — the CLI through the `timeout` attribute its
# `PrismisClient` sets in `cli/src/cli/api_client.py`, the TUI through the
# `ResponseHeaderTimeout` on the transport its `NewClient` builds in
# `tui/internal/api/client.go`. Tie this value to theirs and the client's clock always
# expires first, so the operator sees a generic client-side timeout and never the
# message below that says which source overran. That relationship is enforced by the
# test named `test_server_validation_budget_stays_under_every_client_budget`.
SOURCE_VALIDATION_TIMEOUT = 20.0


async def _validate_source_with_timeout(
    validator: SourceValidator, url: str, type_: str, browser_ua: bool = False
) -> dict | None:
    """Validate a source off the event loop, bounded by SOURCE_VALIDATION_TIMEOUT.

    Shared by add_source and update_source's URL-change branch. `browser_ua` is the
    source's naughty flag: the validator's request sends what the fetch will send.
    Returns the validator's metadata dict (or None) on success; raises
    ValidationError on a timeout or a validation failure, with the same messages both
    call sites used before this was one function.
    """
    try:
        is_valid, error_msg, metadata = await asyncio.wait_for(
            asyncio.to_thread(validator.validate_source, url, type_, browser_ua),
            timeout=SOURCE_VALIDATION_TIMEOUT,
        )
    except TimeoutError as e:
        raise ValidationError(
            f"Source validation timed out after {SOURCE_VALIDATION_TIMEOUT:.0f} seconds"
        ) from e

    if not is_valid:
        raise ValidationError(f"Source validation failed: {error_msg}")

    return metadata


# Configure CORS for local access only
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:*", "http://127.0.0.1:*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files for webapp - MUST be last to avoid intercepting API routes
static_dir = Path(__file__).parent / "static"


def normalize_source_url(url: str, source_type: str) -> str:
    """Normalize special protocol URLs to real URLs.

    Args:
        url: The source URL (may include special protocols)
        source_type: The type of source

    Returns:
        Normalized real URL for storage
    """
    url = url.strip()

    if source_type == "reddit":
        if url.startswith("reddit://"):
            # Convert reddit://rust to https://www.reddit.com/r/rust
            subreddit = url[9:].strip("/")
            return f"https://www.reddit.com/r/{subreddit}"

    elif source_type == "youtube":
        if url.startswith("youtube://"):
            # Convert youtube:// URLs to real YouTube URLs
            channel = url[10:].strip("/")

            # Handle @username format
            if channel.startswith("@"):
                return f"https://www.youtube.com/{channel}"

            # Handle channel IDs (usually start with UC)
            if channel.startswith("UC"):
                return f"https://www.youtube.com/channel/{channel}"

            # A PL id is a playlist. Expanding it as a channel or a handle yields a
            # URL that passes validation and fetches nothing; as a playlist URL the
            # validator refuses it by name, since playlists are unsupported (#65).
            if channel.startswith("PL"):
                return f"https://www.youtube.com/playlist?list={channel}"

            # Default to @handle format
            return f"https://www.youtube.com/@{channel}"

    # Handle RSS protocol
    elif source_type == "rss":
        if url.startswith("rss://"):
            # Convert rss://example.com/feed to https://example.com/feed
            feed_url = url[6:].lstrip("/")

            # Add https:// if not already present
            if not feed_url.startswith(("http://", "https://")):
                return f"https://{feed_url}"
            return feed_url

    # For already-normalized URLs, return as-is
    return url


def extract_name_from_url(url: str, source_type: str) -> str:
    """Extract a human-readable name from a URL.

    Args:
        url: The source URL (already normalized)
        source_type: The type of source

    Returns:
        A reasonable name extracted from the URL
    """
    # For Reddit
    if source_type == "reddit" and "/r/" in url:
        match = re.search(r"/r/([^/\?]+)", url)
        if match:
            return f"r/{match.group(1)}"

    # For YouTube
    if source_type == "youtube":
        if "@" in url:
            match = re.search(r"@([^/\?]+)", url)
            if match:
                return f"@{match.group(1)}"
        elif "/channel/" in url:
            # Use channel ID but truncate if too long
            match = re.search(r"/channel/([^/\?]+)", url)
            if match:
                channel_id = match.group(1)
                return channel_id[:20]

    # For RSS/generic, extract domain
    url_clean = re.sub(r"^https?://", "", url)
    url_clean = re.sub(r"^www\.", "", url_clean)
    domain = url_clean.split("/")[0].split("?")[0]

    return domain.split(".")[0].title() if "." in domain else domain


def _item_kind(item: dict) -> str | None:
    """The item's kind, mirrored out of analysis (SC-5).

    Unlike priority, kind has no column of its own -- the classifier (job 1/2 of
    this work order) stores it only inside the analysis JSON blob -- so getting it
    onto the top level, the same convenience priority already gets, means pulling
    it out here rather than reading a column.
    """
    analysis = item.get("analysis")
    return analysis.get("kind") if isinstance(analysis, dict) else None


def _item_title_only(item: dict) -> bool:
    """The item's title_only flag, mirrored out of analysis (SC-6, readable-content).

    Like kind, title_only has no column of its own -- build_item_analysis stores it
    only inside the analysis JSON blob -- so getting it
    onto the top level, the same convenience kind already gets, means pulling it
    out here rather than reading a column. Absent analysis, a missing key, or a
    non-dict analysis all mirror to False: "not title-only" is the default, not
    a separate presence check every caller would otherwise have to make.
    """
    analysis = item.get("analysis")
    return bool(analysis.get("title_only")) if isinstance(analysis, dict) else False


def _item_title_only_reason(item: dict) -> str | None:
    """The item's title_only_reason, mirrored out of analysis beside `_item_title_only`;
    None when absent, null, or analysis is not a dict."""
    analysis = item.get("analysis")
    if not isinstance(analysis, dict):
        return None
    reason = analysis.get("title_only_reason")
    return reason if isinstance(reason, str) else None


def _item_has_deep_extraction(item: dict) -> bool:
    """Whether the item's full analysis holds a deep_extraction.

    Only meaningful for an item that carries its full analysis (search rows and
    the detail endpoint); a list-view row gets the flag computed in SQL instead.
    """
    analysis = item.get("analysis")
    return isinstance(analysis, dict) and analysis.get("deep_extraction") is not None


def _item_has_composite(item: dict) -> bool:
    """Whether the item's full analysis holds its story's written composite; a
    list-view row gets the flag computed in SQL instead."""
    analysis = item.get("analysis")
    return isinstance(analysis, dict) and analysis.get("composite") is not None


def _parse_kind_filter(kind: str | None) -> list[str]:
    """Parse and validate a comma-separated `kind` query param (SC-3/SC-5).

    Shared by /api/entries and /api/search so the validation -- and the 422 message
    naming every valid kind -- can never drift between the two copies (SC-3: "exactly
    the same validation /api/entries uses, one shared helper, not a second copy").
    Kept outside each endpoint's try/except so a bad value reaches the client as its
    own 422 rather than a generic 500.

    Returns:
        The parsed kind values, or an empty list when `kind` is None/empty.

    Raises:
        ValidationError: if any value isn't one of the ten kinds in KINDS.
    """
    if not kind:
        return []
    kinds = [k.strip() for k in kind.split(",")]
    invalid_kinds = [k for k in kinds if k not in KINDS]
    if invalid_kinds:
        raise ValidationError(
            f"Invalid kind value(s): {', '.join(invalid_kinds)}. Must be one of: "
            f"{', '.join(KINDS)}"
        )
    return kinds


@app.post(
    "/api/sources", response_model=APIResponse, dependencies=[Depends(verify_api_key)]
)
async def add_source(
    request: SourceRequest,
    storage: Storage = Depends(get_storage),
    validator: SourceValidator = Depends(get_validator),
) -> APIResponse:
    """Add a new content source.

    Normalizes the URL, validates it, and adds to the database.
    """
    try:
        # Normalize the URL to a real URL
        normalized_url = normalize_source_url(request.url, request.type)

        # Use provided name or auto-generate one
        name = request.name
        if not name:
            name = extract_name_from_url(normalized_url, request.type)

        # Validate the source off the event loop — validate_source blocks on network
        metadata = await _validate_source_with_timeout(
            validator, normalized_url, request.type, request.naughty
        )

        # A bare YouTube custom URL validates through its page and comes back as the
        # channel's @handle; store that form, the one every other channel has.
        if metadata and metadata.get("canonical_url"):
            normalized_url = metadata["canonical_url"]
            if not request.name:
                name = extract_name_from_url(normalized_url, request.type)

        # Use display name from metadata if available (e.g., for Reddit subreddits)
        if metadata and "display_name" in metadata:
            name = metadata["display_name"]

        # Add to database
        source_id = storage.add_source(
            normalized_url, request.type, name, naughty=request.naughty
        )

        return APIResponse(
            success=True,
            message="Source added successfully",
            data={
                "id": source_id,
                "url": normalized_url,
                "type": request.type,
                "name": name,
                "naughty": request.naughty,
            },
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to add source", e) from e


@app.get(
    "/api/sources",
    dependencies=[Depends(verify_api_key)],
)
async def get_sources(storage: Storage = Depends(get_storage)) -> dict:
    """Get all configured sources, each with its standing and its record (the stories
    it led onto rung 1 or 2 in the last 90 days, and the votes on them)."""
    try:
        sources = storage.get_all_sources()
        records = storage.source_records()

        # Convert to response models
        source_responses = []
        for source in sources:
            source_responses.append(
                SourceResponse(
                    id=source["id"],
                    url=source["url"],
                    type=source["type"],
                    name=source.get("name"),
                    active=source.get("active", True),
                    last_fetched=source.get("last_fetched_at"),
                    error_count=source.get("error_count", 0),
                    last_error=source.get("last_error"),
                    naughty=source.get("naughty", False),
                    health=source.get("health"),
                    attention=source.get("attention", False),
                    entries_served=source.get("entries_served"),
                    newest_item_at=source.get("newest_item_at"),
                    next_fetch_at=source.get("next_fetch_at"),
                    kept_health=source.get("kept_health"),
                    kept_at=source.get("kept_at"),
                    created_at=source.get("created_at"),
                    standing=source.get("standing"),
                    record=SourceRecord(**records.get(source["id"], {})),
                )
            )

        return {
            "success": True,
            "message": f"Retrieved {len(source_responses)} sources",
            "data": {"sources": source_responses, "total": len(source_responses)},
        }

    except Exception as e:
        raise _server_error("Failed to get sources", e) from e


@app.patch(
    "/api/sources/{source_id}",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def update_source(
    source_id: str,
    request: SourceUpdateRequest,
    storage: Storage = Depends(get_storage),
    validator: SourceValidator = Depends(get_validator),
) -> APIResponse:
    """Update a content source (name, URL and/or naughty).

    Only the fields the request carries change; an absent field keeps its stored
    value, so a rename leaves the naughty flag as it was.
    """
    try:
        # Get the existing source first
        sources = storage.get_all_sources()
        source = next((s for s in sources if s["id"] == source_id), None)

        if not source:
            raise NotFoundError("Source", source_id)

        # Prepare update data - only update fields that are provided
        update_data: dict[str, Any] = {}
        source_type = request.type or source["type"]
        naughty = source["naughty"] if request.naughty is None else request.naughty

        # Update URL if provided and different
        if request.url and request.url != source["url"]:
            # Normalize the new URL
            normalized_url = normalize_source_url(request.url, source_type)

            # Validate off the event loop — validate_source blocks on network
            metadata = await _validate_source_with_timeout(
                validator, normalized_url, source_type, naughty
            )
            if metadata and metadata.get("canonical_url"):
                normalized_url = metadata["canonical_url"]

            update_data["url"] = normalized_url

        # Update name if provided
        if request.name is not None:  # Allow empty string to clear name
            update_data["name"] = request.name

        if request.naughty is not None:
            update_data["naughty"] = request.naughty

        # Only update if there are changes
        if update_data:
            success = storage.update_source(source_id, update_data)

            if not success:
                raise ServerError("Failed to update source")

        return APIResponse(
            success=True,
            message="Source updated successfully",
            data={"id": source_id, **update_data},
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to update source", e) from e


@app.delete(
    "/api/sources/{source_id}",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def delete_source(
    source_id: str, storage: Storage = Depends(get_storage)
) -> APIResponse:
    """Delete a content source.

    This will cascade delete all content from this source.
    """
    try:
        success = storage.remove_source(source_id)

        if not success:
            raise NotFoundError("Source", source_id)

        return APIResponse(
            success=True, message="Source removed successfully", data={"id": source_id}
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to remove source", e) from e


@app.patch(
    "/api/entries/{content_id}",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def update_content(
    content_id: str,
    request: ContentUpdateRequest,
    storage: Storage = Depends(get_storage),
) -> APIResponse:
    """Update content properties (read status, favorited, interesting_override).

    This endpoint allows clients to update content metadata.
    At least one field must be provided in the request.
    """
    try:
        # Build kwargs for update_content_status
        # Only pass user_feedback if it was explicitly provided in the request
        update_kwargs: dict[str, Any] = {
            "read": request.read,
            "favorited": request.favorited,
            "interesting_override": request.interesting_override,
        }

        # Distinguish "not provided" from "explicitly set to null". hasattr cannot:
        # user_feedback is a declared field on the model, so it is always present as an
        # attribute and hasattr is unconditionally true. Passing None then misses
        # storage's "__NOT_PROVIDED__" sentinel, so every PATCH that omitted the field
        # wrote user_feedback = NULL — the web UI's mark-read sends {"read": true}
        # alone, so reading an item you had voted on erased the vote. model_fields_set
        # holds only the keys the caller actually sent.
        if "user_feedback" in request.model_fields_set:
            update_kwargs["user_feedback"] = request.user_feedback

        # Update content status
        success = storage.update_content_status(content_id, **update_kwargs)

        if not success:
            raise NotFoundError("Content", content_id)

        # Get updated content to return current state
        updated_content = storage.get_content_by_id(content_id)

        return APIResponse(
            success=True,
            message="Content updated successfully",
            data={
                "id": content_id,
                "read": updated_content["read"] if updated_content else None,
                "favorited": updated_content["favorited"] if updated_content else None,
                "interesting_override": updated_content["interesting_override"]
                if updated_content
                else None,
                "user_feedback": updated_content.get("user_feedback")
                if updated_content
                else None,
            },
        )

    except APIError:
        raise  # Re-raise our custom errors
    except ValueError as e:
        raise ValidationError(str(e)) from e
    except Exception as e:
        raise _server_error("Failed to update content", e) from e


@app.patch(
    "/api/sources/{source_id}/pause",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def pause_source(
    source_id: str, storage: Storage = Depends(get_storage)
) -> APIResponse:
    """Pause a content source (set inactive).

    The source will remain in the database but won't be fetched.
    """
    try:
        success = storage.pause_source(source_id)

        if not success:
            raise NotFoundError("Source", source_id)

        return APIResponse(
            success=True,
            message="Source paused successfully",
            data={"id": source_id, "active": False},
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to pause source", e) from e


@app.patch(
    "/api/sources/{source_id}/resume",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def resume_source(
    source_id: str, storage: Storage = Depends(get_storage)
) -> APIResponse:
    """Resume a paused content source (set active).

    The source will be fetched again in the next cycle.
    Error count will be reset.
    """
    try:
        success = storage.resume_source(source_id)

        if not success:
            raise NotFoundError("Source", source_id)

        return APIResponse(
            success=True,
            message="Source resumed successfully",
            data={"id": source_id, "active": True},
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to resume source", e) from e


@app.patch(
    "/api/sources/{source_id}/keep",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def keep_source(
    source_id: str, storage: Storage = Depends(get_storage)
) -> APIResponse:
    """Keep a flagged source's current health so it stops raising the warning.

    The keep answers that one state: the next change of the source's health ends it.
    A source with nothing flagged answers 400.
    """
    try:
        try:
            kept = storage.keep_source(source_id)
        except ValueError as e:
            raise APIError(
                400, f"Source {source_id} has nothing to keep: it raises no warning"
            ) from e

        if not kept:
            raise NotFoundError("Source", source_id)

        return APIResponse(
            success=True, message="Source kept successfully", data={"id": source_id}
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to keep source", e) from e


@app.patch(
    "/api/sources/{source_id}/standing",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def set_source_standing(
    source_id: str,
    request: SourceStandingRequest,
    storage: Storage = Depends(get_storage),
) -> APIResponse:
    """Set a source's standing for the ladder: 'demoted', 'strong', or null to unmark
    it. The next ladder pass re-ranks every open story holding its rows. Any other
    value answers 422.
    """
    try:
        if not storage.set_source_standing(source_id, request.standing):
            raise NotFoundError("Source", source_id)

        return APIResponse(
            success=True,
            message="Source standing set successfully",
            data={"id": source_id, "standing": request.standing},
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to set source standing", e) from e


@app.patch(
    "/api/sources/{source_id}/unkeep",
    response_model=APIResponse,
    dependencies=[Depends(verify_api_key)],
)
async def unkeep_source(
    source_id: str, storage: Storage = Depends(get_storage)
) -> APIResponse:
    """Clear a source's keep, so a flagged health raises the warning again."""
    try:
        if not storage.unkeep_source(source_id):
            raise NotFoundError("Source", source_id)

        return APIResponse(
            success=True, message="Source unkept successfully", data={"id": source_id}
        )

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to unkeep source", e) from e


# Fields a compact item keeps, and the only ones it carries: compact responses dump
# with exclude_unset, so a dropped field is absent rather than default-filled (#95).
_COMPACT_FIELDS = frozenset(
    {
        "id",
        "title",
        "url",
        "priority",
        "kind",
        "title_only",
        "title_only_reason",
        "published_at",
        "surfaced_at",
        "source_name",
        "summary",
        "display_title",
    }
)
_ENTRIES_COMPACT_FIELDS = _COMPACT_FIELDS | {"duplicate_count", "duplicate_sources"}
_SEARCH_COMPACT_FIELDS = _COMPACT_FIELDS | {"relevance_score", "label"}

# The publisher text a withheld search hit is served without (publisher's item_label):
# its id, url, source, priority, kind, score and dates still say which item it is.
_WITHHELD_HIT_TEXT = {
    "title": "",
    "display_title": None,
    "summary": None,
    "content": None,
    "analysis": None,
}


def _json_text(value: dict[str, Any]) -> str:
    """JSON text encoded the way a FastAPI dict response is (starlette JSONResponse)."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")
    )


def _item_story_sources(item: dict) -> tuple[int, list[str] | None]:
    """The entry's duplicate_count and duplicate_sources, read off its story record
    (analysis.story, written by storage's refresh_story): the story's member count, the
    rows its SOURCES list, and, when it has more than one member, the names of its
    distinct feeds. A lead of a story of one, or a row with no record, is (1, None)."""
    analysis = item.get("analysis")
    story = analysis.get("story") if isinstance(analysis, dict) else None
    if not isinstance(story, dict):
        return 1, None
    members = story.get("members")
    sources = story.get("sources")
    if (
        not isinstance(members, list)
        or len(members) < 2
        or not isinstance(sources, list)
    ):
        return 1, None
    return len(members), [str(name) for name in sources]


def _mirror_entry_fields(item: dict) -> None:
    """Put kind, title_only, title_only_reason, duplicate_count and duplicate_sources
    on the entry's top level.

    None of them has a column of its own (unlike priority): every read path stores
    them only inside the analysis JSON.
    """
    item["kind"] = _item_kind(item)
    item["title_only"] = _item_title_only(item)
    item["title_only_reason"] = _item_title_only_reason(item)
    item["duplicate_count"], item["duplicate_sources"] = _item_story_sources(item)


async def _stream_entries(
    head: str,
    tail: str,
    items: Iterable[dict],
    *,
    view: str,
    compact: bool,
) -> AsyncGenerator[str, None]:
    """Write the entries envelope around `items`, serializing one item at a time.

    `items` may be a database cursor's iterator: each item is mapped, written and
    dropped before the next is read, so memory does not grow with the item count.
    """
    exclude = {"content"} if view == "list" else None
    try:
        yield head
        first = True
        for item in items:
            _mirror_entry_fields(item)
            if compact:
                item = {k: v for k, v in item.items() if k in _ENTRIES_COMPACT_FIELDS}
            # INV-API-TS-4: route through Pydantic model so @field_serializer fires
            # on every datetime field.
            text = _json_text(
                ContentItemModel(**item).model_dump(
                    mode="json", exclude=exclude, exclude_unset=compact
                )
            )
            yield text if first else "," + text
            first = False
        yield tail
    finally:
        close = getattr(items, "close", None)
        if close is not None:
            close()


def _parse_iso_param(name: str, value: str) -> datetime:
    """An ISO 8601 query parameter as a datetime, or a ValidationError naming the
    parameter: the TUI shows this text, so it has to say which one was wrong."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValidationError(
            f"Invalid ISO8601 timestamp: {value} (query parameter {name}). "
            "Expected format: 2025-11-05T12:00:00Z"
        ) from e


@app.get("/api/entries", dependencies=[Depends(verify_api_key)])
async def get_content(
    request: Request,
    priority: str | None = Query(
        None,
        description="Filter by priority level(s). Single: 'high' or comma-separated: 'high,medium,low'",
    ),
    kind: str | None = Query(
        None,
        description="Filter by kind(s). Single: 'release' or comma-separated: 'release,question'",
    ),
    unread_only: bool = Query(False),
    include_archived: bool = Query(False),
    interesting_override: bool | None = Query(
        None, description="Filter by interesting_override flag"
    ),
    limit: int = Query(50, le=10000, ge=1),
    since: str | None = Query(None, description="ISO8601 timestamp to filter content"),
    since_hours: int | None = Query(
        None, ge=1, le=720, description="Hours to look back (convenience parameter)"
    ),
    changed_since: str | None = Query(
        None,
        description="ISO8601 timestamp: only items whose row changed after it "
        "(new, re-scored, voted, read); the marker a syncing client advances",
    ),
    sort_by: str | None = Query(
        None,
        description="Sort order: 'priority' (default), 'date', or 'unread'",
    ),
    source: str | None = Query(
        None, description="Filter by source name (case-insensitive substring match)"
    ),
    compact: bool = Query(
        False, description="Return compact format (excludes content and analysis)"
    ),
    view: Literal["full", "list"] = Query(
        "full",
        description=(
            "'full' (default) returns every field including content and the whole "
            "analysis; 'list' omits content and cuts analysis to the list keys"
        ),
    ),
    storage: Storage = Depends(get_storage),
) -> StreamingResponse:
    """Get content items with optional filtering.

    Args:
        priority: Filter by priority level(s). Single value ('high', 'medium', 'low') or
                 comma-separated ('high,medium,low')
        kind: Filter by kind(s) (SC-5). Single value or comma-separated, from the ten
              kinds declared in kind_classifier.KINDS
        unread_only: Only return unread items (default: False)
        include_archived: Include archived content (default: False)
        interesting_override: Filter by interesting_override flag (default: None)
        limit: Maximum number of items to return (1-10000, default: 50)
        since: ISO8601 timestamp to filter content (e.g., '2025-11-05T12:00:00Z')
        since_hours: Hours to look back (1-720). Convenience parameter - converted to timestamp.
                     If neither since nor since_hours provided, returns all content.
        sort_by: Sort order - 'priority' (default), 'date', or 'unread'
        source: Filter results to sources containing this substring (case-insensitive)
        compact: Return compact format for LLM consumption
        view: 'full' (default, today's fields) or 'list' (no content, analysis cut to
              the list keys, plus has_deep_extraction and has_composite)
        storage: Storage instance injected by FastAPI
        request: Carries the item count to the request-logging middleware

    Returns:
        The same JSON envelope a dict return would send, written item by item as rows
        come off the database cursor. Parameter errors raise before the stream starts,
        so they still get the JSON error envelope.
    """
    # Parse and validate priority parameter (supports comma-separated values)
    priorities: list[str] = []
    if priority:
        priorities = [p.strip() for p in priority.split(",")]
        invalid = [p for p in priorities if p not in ["high", "medium", "low"]]
        if invalid:
            raise ValidationError(
                f"Invalid priority value(s): {', '.join(invalid)}. Must be one of: high, medium, low"
            )

    # Parse and validate kind parameter (supports comma-separated values, SC-5).
    kinds = _parse_kind_filter(kind)
    kind_filter = kinds or None

    # Validate sort_by parameter
    valid_sort_options = ["priority", "date", "unread"]
    effective_sort = sort_by if sort_by in valid_sort_options else "priority"

    try:
        # Convert time parameters to datetime for storage layer
        since_dt: datetime | None = None
        if since_hours:
            since_dt = datetime.now(UTC) - timedelta(hours=since_hours)
        elif since:
            since_dt = _parse_iso_param("since", since)
        changed_since_dt = (
            _parse_iso_param("changed_since", changed_since) if changed_since else None
        )

        # One bounded SQL read: filter, sort and LIMIT all run in SQLite. The kind
        # filter is part of that WHERE clause, applied before the LIMIT
        # (search-kind-filter SC-2/SC-5).
        filters: ContentListFilters = {
            "since": since_dt,
            "changed_since": changed_since_dt,
            "include_archived": include_archived,
            "source_filter": source,
            "kind_filter": kind_filter,
            "priorities": priorities or None,
            "unread_only": unread_only,
            "interesting": interesting_override is True,
        }
        # Streamed: rows come off one cursor and are written as they arrive, so the
        # response never holds `limit` items. The count has to be known before the
        # first byte (the message names it), so it is its own narrow query. The
        # storage connection stays open until the stream ends: FastAPI runs the
        # get_storage exit after the response is sent. Each row is a listed story lead
        # (the view listed_leads), its copies counted on its story record.
        count = storage.count_content_list(limit, **filters)
        items = storage.iter_content_list(
            limit, view=view, sort_by=effective_sort, **filters
        )
        request.state.item_count = count

        # The envelope with no items: the stream writes the items between its head
        # and its tail.
        envelope = _json_text(
            ContentResponse(
                success=True,
                message=f"Retrieved {count} content items",
                data=ContentResponseData(
                    items=[],
                    total=count,
                    filters_applied={
                        "priority": priority,
                        "kind": kind,
                        "unread_only": unread_only,
                        "include_archived": include_archived,
                        "interesting_override": interesting_override,
                        "limit": limit,
                        "since": since,
                        "since_hours": since_hours,
                        "sort_by": effective_sort,
                        "source": source,
                        "compact": compact,
                    },
                ),
            ).model_dump(mode="json")
        )
        head, _, tail = envelope.partition('"items":[]')
        return StreamingResponse(
            _stream_entries(
                head + '"items":[',
                "]" + tail,
                items,
                view=view,
                compact=compact,
            ),
            media_type="application/json",
        )

    except APIError:
        raise  # a validation error stays its own 4xx, not a generic 500
    except Exception as e:
        raise _server_error("Failed to get content", e) from e


@app.get("/api/version", dependencies=[Depends(verify_api_key)])
async def get_version() -> dict:
    """Report the running daemon version (API key required).

    Deliberately not part of /health: that endpoint is unauthenticated, and an
    unauthenticated version string tells a scanner which build to aim at.
    """
    return {
        "success": True,
        "message": "Version retrieved",
        "data": {"version": __version__},
    }


@app.get("/api/drift", dependencies=[Depends(verify_api_key)])
async def get_drift(storage: Storage = Depends(get_storage)) -> dict:
    """Get the latest drift check: the last 24 hours' measured share against its
    usual level, and whether it flagged. The share is of the check's measure:
    rung4_share, the laddered stories folded away, or null_priority on a check stored
    before the ladder.

    Returns:
        JSON response whose data is the latest check's fields (checked_at,
        window_items, window_null, share, baseline, baseline_windows, deviation,
        threshold, flagged, reason, measure), or null before the first check has run.
    """
    try:
        check = storage.latest_drift_check()
        return {
            "success": True,
            "message": "Drift check retrieved"
            if check
            else "No drift check has run yet",
            "data": check,
        }
    except Exception as e:
        raise _server_error("Failed to get drift check", e) from e


@app.get("/api/services", dependencies=[Depends(verify_api_key)])
async def get_services() -> dict:
    """Get each configured LLM service's circuit breaker state, read from the daemon's
    own breaker registry, and the plain warning lines every surface prints.

    Services are listed in role order (breaker_wording.ROLES), one entry per service
    name with every role that names it. A service's api_key, base_url and model never
    leave the daemon: its provider is named from its base_url's hostname alone.

    Returns:
        JSON response whose data.services lists, per service, name, roles, state
        (closed, open or half_open), failure_count, opened_at and recovery_in_seconds
        (both null for a breaker that has never opened), provider, and paused (what
        its roles stop while its breaker is not closed); and whose data.warnings holds
        one line per provider with a breaker not closed, empty when every one is.
    """
    try:
        config = Config.from_file()
        roles_by_service: dict[str, list[str]] = {}
        for role, _ in breaker_wording.ROLES:
            service = getattr(config, f"llm_{role}_service")
            roles_by_service.setdefault(service, []).append(role)

        services = []
        for name, roles in roles_by_service.items():
            status = get_circuit_breaker(name).get_status()
            service_config = config.services.get(name)
            services.append(
                {
                    "name": name,
                    "roles": roles,
                    "state": status["state"],
                    "failure_count": status["failure_count"],
                    "opened_at": status.get("opened_at"),
                    "recovery_in_seconds": status.get("recovery_in_seconds"),
                    "provider": breaker_wording.provider_name(
                        service_config.base_url if service_config else ""
                    ),
                    "paused": breaker_wording.paused_text(roles),
                }
            )

        not_closed = sum(1 for s in services if s["state"] != CircuitState.CLOSED.value)
        return {
            "success": True,
            "message": f"{not_closed} of {len(services)} service(s) not closed",
            "data": {
                "services": services,
                "warnings": breaker_wording.breaker_warnings(services),
            },
        }
    except Exception as e:
        raise _server_error("Failed to get services", e) from e


@app.get("/api/kinds", dependencies=[Depends(verify_api_key)])
async def get_kinds(
    since_hours: int | None = Query(
        None, ge=1, le=720, description="Hours to look back (convenience parameter)"
    ),
    storage: Storage = Depends(get_storage),
) -> dict:
    """Get the kinds actually present among non-archived content (gh #84).

    The web UI has no database of its own, so its kind filter is built from this
    endpoint's response rather than a second hardcoded copy of the ten kinds
    declared in kind_classifier.KINDS -- the same problem the TUI's own kind cycle
    solves locally via GetDistinctKinds over its database.

    Args:
        since_hours: Hours to look back (1-720), the same convenience parameter
            /api/entries takes. If omitted, considers all non-archived content.
        storage: Storage instance injected by FastAPI

    Returns:
        JSON response with the sorted, de-duplicated list of kind values present
        in the window. Empty list (not an error) when none qualify.
    """
    try:
        since_dt: datetime | None = None
        if since_hours:
            since_dt = datetime.now(UTC) - timedelta(hours=since_hours)

        kinds = storage.get_distinct_kinds(since=since_dt)

        return {
            "success": True,
            "message": f"Retrieved {len(kinds)} kind(s)",
            "data": {"kinds": kinds, "since_hours": since_hours},
        }

    except Exception as e:
        raise _server_error("Failed to get kinds", e) from e


@app.get("/api/search", dependencies=[Depends(verify_api_key)])
async def semantic_search(
    request: Request,
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(20, le=50, ge=1, description="Maximum results to return"),
    min_score: float = Query(
        0.1,
        ge=0.0,
        le=1.0,
        description="Minimum relevance score (default 0.1 filters near-zero noise; pass 0.0 to disable)",
    ),
    source: str | None = Query(
        None, description="Filter by source name (case-insensitive substring match)"
    ),
    kind: str | None = Query(
        None,
        description="Filter by kind(s) (SC-3). Single: 'release' or comma-separated: 'release,question'",
    ),
    author: str | None = Query(
        None, description="Filter by author (case-insensitive substring match)"
    ),
    compact: bool = Query(
        False, description="Return compact format (excludes content and analysis)"
    ),
    storage: Storage = Depends(get_storage),
    config: Config = Depends(get_config),
) -> dict:
    """Search across all content by meaning and by words (Storage.search_content).

    Story leads come from two lists, the rows whose row vectors are nearest the query
    and the rows whose full text best matches its words, ordered by each lead's best
    rank in either. Each is scored 80% semantic match (its story's best row vector) +
    10% priority + 10% authority. Each hit carries its label (publisher's item_label):
    story, pre-story or withheld; a withheld hit carries no title, display_title,
    summary, content or analysis.

    Args:
        q: Search query text
        limit: Maximum number of results (1-50, default: 20)
        min_score: Minimum relevance score filter (0.0-1.0, default: 0.1
            filters near-zero noise; pass 0.0 to disable)
        source: Filter results to sources containing this substring (case-insensitive)
        kind: Filter by kind(s) (SC-3). Single value or comma-separated, from the ten
              kinds declared in kind_classifier.KINDS. Constrains each list's
              candidate query itself (SC-1), same as /api/entries' validation (SC-3).
        author: Filter results to items whose analysis.metrics.author contains this
            substring (case-insensitive). Constrains both candidate queries like
            kind; an item with no stored author never matches.
        compact: Return compact format for LLM consumption
        storage: Storage instance injected by FastAPI
        config: Config instance injected by FastAPI; its kind service decides
            whether the injection check is configured

    Returns:
        JSON response with ranked search results including relevance_score and label
    """
    # Parse and validate kind parameter (SC-3). Kept outside the try/except below,
    # like /api/entries' identical check, so a bad value reaches the client as its
    # own 422 rather than getting wrapped into a generic 500 by the except below.
    kinds = _parse_kind_filter(kind)

    try:
        # Initialize embedder and generate query embedding
        # Offloaded: the model load and encode are CPU-bound and would stall the loop.
        query_embedding = await asyncio.to_thread(_embed_text, q)

        results = storage.search_content(
            query_embedding=query_embedding,
            query_text=q,
            limit=limit,
            min_score=min_score,
            source_filter=source,
            kind_filter=kinds or None,
            author_filter=author,
        )

        # SC-3/SC-5: mirror kind onto the top level the way /api/entries already
        # does -- kind has no column of its own, so it comes out of analysis here.
        # The label is read from the full analysis before a withheld hit loses it.
        check_enabled = bool(config.llm_kind_service)
        for item in results:
            item["kind"] = _item_kind(item)
            item["title_only"] = _item_title_only(item)
            item["title_only_reason"] = _item_title_only_reason(item)
            item["has_deep_extraction"] = _item_has_deep_extraction(item)
            item["has_composite"] = _item_has_composite(item)
            item["label"] = item_label(item.get("analysis"), check_enabled)
            if item["label"] == "withheld":
                item.update(_WITHHELD_HIT_TEXT)

        # Filter to compact fields if requested
        if compact:
            results = [
                {k: v for k, v in item.items() if k in _SEARCH_COMPACT_FIELDS}
                for item in results
            ]

        request.state.item_count = len(results)

        # INV-API-TS-4: same Pydantic-routed path as /api/entries.
        return ContentResponse(
            success=True,
            message=f"Found {len(results)} results for '{q}'",
            data=ContentResponseData(
                items=[ContentItemModel(**item) for item in results],
                total=len(results),
                query=q,
                filters_applied={
                    "limit": limit,
                    "min_score": min_score,
                    "source": source,
                    "kind": kind,
                    "author": author,
                    "compact": compact,
                },
            ),
        ).model_dump(mode="json", exclude_unset=compact)

    except Exception as e:
        raise _server_error("Failed to search content", e) from e


@app.get("/api/entries/{content_id}", dependencies=[Depends(verify_api_key)])
async def get_entry_summary(
    content_id: str,
    include: str | None = Query(None),
    storage: Storage = Depends(get_storage),
    config: Config = Depends(get_config),
) -> dict:
    """Get a single content entry by ID.

    By default returns summary without content field for performance.
    Use ?include=content to get full entry data.

    Args:
        content_id: UUID of the content entry
        include: Optional fields to include ('content' for full entry)
        storage: Storage instance injected by FastAPI
        config: Config instance injected by FastAPI; its kind service decides
            whether the injection check is configured

    Returns:
        JSON response with entry metadata (excludes content field by default)
        or full entry when include=content, carrying its display_title and the
        layout every surface renders it in (layout.py), labelled story, pre-story
        or withheld (publisher's item_label). A withheld entry keeps its text.

    Raises:
        NotFoundError: If entry with given ID doesn't exist
    """
    try:
        entry = storage.get_content_by_id(content_id)

        if not entry:
            raise NotFoundError("Entry", content_id)

        # The same top-level fields the /api/entries list mirrors out of the analysis
        # JSON -- without this, ContentItemModel's defaults would report every entry
        # as unclassified and every story as uncounted.
        _mirror_entry_fields(entry)
        entry["has_deep_extraction"] = _item_has_deep_extraction(entry)
        entry["has_composite"] = _item_has_composite(entry)
        entry["layout"] = layout(entry, storage.members_of(content_id) or [])
        entry["layout"]["label"] = item_label(
            entry.get("analysis"), bool(config.llm_kind_service)
        )

        # INV-API-TS-4: route through ContentItemModel so @field_serializer emits RFC3339 datetimes
        if include == "content":
            entry_data = ContentItemModel(**entry).model_dump(mode="json")
        else:
            entry_data = ContentItemModel(**entry).model_dump(
                mode="json", exclude={"content"}
            )

        return {
            "success": True,
            "message": "Entry retrieved successfully",
            "data": entry_data,
        }

    except APIError:
        raise  # Re-raise our custom errors
    except Exception as e:
        raise _server_error("Failed to get entry", e) from e


@app.get("/api/entries/{content_id}/members", dependencies=[Depends(verify_api_key)])
async def get_entry_members(
    content_id: str, storage: Storage = Depends(get_storage)
) -> dict:
    """List the story an entry belongs to: its lead first, then its members by
    fetched_at, each with id, title, url, source name and type, fetched_at, whether it
    leads, its article_url and discussion_url, and its comments, score and views
    (Storage.members_of; each None when the member has none). A pending entry, not yet
    placed in a story, is listed alone.

    Raises:
        NotFoundError: If entry with given ID doesn't exist
    """
    try:
        members = await asyncio.to_thread(storage.members_of, content_id)
        if members is None:
            raise NotFoundError("Entry", content_id)
        return {
            "success": True,
            "message": f"Retrieved {len(members)} story members",
            "data": {
                "items": [
                    StoryMemberModel(**member).model_dump(mode="json")
                    for member in members
                ]
            },
        }
    except APIError:
        raise
    except Exception as e:
        raise _server_error("Failed to get story members", e) from e


@app.get("/api/entries/{content_id}/raw", dependencies=[Depends(verify_api_key)])
async def get_entry_raw(
    content_id: str, storage: Storage = Depends(get_storage)
) -> PlainTextResponse:
    """Get raw content of a single entry as plain text.

    This endpoint returns only the content field as plain text,
    suitable for piping to external tools like fabric.

    Args:
        content_id: UUID of the content entry
        storage: Storage instance injected by FastAPI

    Returns:
        Plain text response with content field only

    Raises:
        NotFoundError: If entry with given ID doesn't exist (404 plain text)
    """
    try:
        entry = storage.get_content_by_id(content_id)

        if not entry:
            return PlainTextResponse("Not found", status_code=404)

        # Extract content field, handle missing gracefully
        content = entry.get("content", "")

        return PlainTextResponse(content or "")

    except Exception as e:
        # Plain text, but the same rule as _server_error: the detail goes to the log.
        logger.exception("Failed to get entry content")
        message = _server_error("Failed to get entry content", e).message
        return PlainTextResponse(f"Error: {message}", status_code=500)


def _write_story(
    storage: Storage, story_id: str, services: WriterServices
) -> WriteReport:
    """Write one story through the writer, with an Embedder for its lead's vector;
    blocking, so call via asyncio.to_thread (the model load happens there too)."""
    from .embeddings import Embedder

    return write_stories(
        storage,
        datetime.now(UTC),
        [story_id],
        services=services,
        embedder=Embedder(),
    )


def _composite_reply(message: str, story: dict) -> dict:
    """The extract reply for a written story: its lead's composite and summary, the
    entry the list shows for it."""
    return {
        "success": True,
        "message": message,
        "data": {
            "composite": story["analysis"]["composite"],
            "summary": story.get("summary"),
        },
    }


@app.post("/api/entries/{content_id}/extract", dependencies=[Depends(verify_api_key)])
async def extract_entry(
    content_id: str,
    storage: Storage = Depends(get_storage),
    config: Config = Depends(get_config),
) -> dict:
    """Return a content entry's written story, writing it when there is none.

    Idempotent: a row with `analysis.composite` returns it, a member of a written
    story returns its lead's, and a row with only an older `analysis.deep_extraction`
    returns that, each without an LLM call (INV-004). Otherwise the row's whole story
    is written through the writer (writer.py) -- for a story of one, the one-article
    write -- and its lead's composite returned.

    Args:
        content_id: UUID of the content entry
        storage: Storage instance injected by FastAPI
        config: Config naming the writer's services, injected by FastAPI

    Returns:
        JSON with `data.composite` (the layout: {headline, summary, body as [{title,
        text}], deep_synthesis on a rung in layout.SYNTHESIS_RUNGS only, an object of
        the non-empty lenses keyed as layout.LENSES orders them, quotes, links as
        [{title, url}], tools, members, model, written_at, version}; a version-2
        composite not yet rewritten holds key_points and confirmed_vs_reported in place
        of body, and links as URLs; a story written before the layout and not yet
        rewritten returns its {headline, quotes, urls, tools, members, model,
        written_at}) and `data.summary` (the story's written summary), or
        `data.deep_extraction` for a row that has only that.

    Raises:
        ServiceUnavailableError (503): a writer service's circuit breaker is open
            (reason=`circuit_open`).
        NotFoundError (404): Entry with given ID not found.
        ValidationError (422): the entry is not yet placed in a story, or every row
            of its story is withheld from the writer.
        APIError (409): the story was regrouped or removed while it was written, so
            no composite was stored; a repeat request writes it as it now stands.
        ServerError (500): the write failed.
    """
    # Lock serializes the check-call-write sequence per story -- keyed on the
    # story's lead, so POSTs for its lead and for any member share one lock --
    # so two concurrent first-extract POSTs do not both write it
    # (INV-EXTRACT-RACE-1). The second caller waits, then re-reads the now-
    # populated analysis and returns via the cached path (INV-004 preserved).
    lock_key = next(iter(storage.story_ids_of([content_id])), None) or content_id
    async with _get_extract_lock(lock_key):
        entry = storage.get_content_by_id(content_id)
        if not entry:
            raise NotFoundError("Entry", content_id)

        analysis = entry.get("analysis") or {}
        if isinstance(analysis.get("composite"), dict):
            return _composite_reply("Existing story returned", entry)

        story_id = next(iter(storage.story_ids_of([content_id])), None)
        if story_id and story_id != content_id:
            lead = storage.get_content_by_id(story_id)
            lead_composite = ((lead or {}).get("analysis") or {}).get("composite")
            if lead is not None and isinstance(lead_composite, dict):
                return _composite_reply("Existing story returned", lead)

        # A row from before story writing keeps the extraction it was given.
        if "deep_extraction" in analysis:
            return {
                "success": True,
                "message": "Existing extraction returned",
                "data": {"deep_extraction": analysis["deep_extraction"]},
            }

        if not story_id:
            raise ValidationError(
                "Entry is not yet placed in a story; it is written once it is"
            )

        try:
            report = await asyncio.to_thread(
                _write_story, storage, story_id, WriterServices.from_config(config)
            )
        except Exception as e:
            raise _server_error("Story writing failed", e) from e
        if story_id in report.circuit_open:
            raise ServiceUnavailableError(
                f"Story writing unavailable: {report.failed[0]}",
                reason="circuit_open",
            )
        if report.failed:
            raise _server_error(
                "Story writing failed", RuntimeError("; ".join(report.failed))
            )
        if story_id in report.withheld:
            raise ValidationError(
                "Entry's story was not written: every row of it is withheld from the "
                "writer (flagged with no usable spans to cut, or not yet checked for "
                "injected instructions)"
            )

        # Read the lead back whatever the outcome: a story the cycle wrote first
        # comes back unchanged with its composite stored, and a story regrouped or
        # removed mid-write comes back with none.
        lead = storage.get_content_by_id(story_id)
        composite = ((lead or {}).get("analysis") or {}).get("composite")
        if lead is None or not isinstance(composite, dict):
            raise APIError(
                409,
                "Entry's story changed while it was being written (regrouped or "
                "removed), so nothing was stored; ask again",
            )
        # Pop the lock entry now that write-back is complete. Done while still
        # holding the lock so queued waiters re-create a fresh lock on their
        # next acquire and immediately hit the cached-return path above.
        # Bounds registry size to in-flight content_ids only.
        _extract_locks.pop(lock_key, None)
        return _composite_reply("Story written", lead)


@app.get("/health")
async def health_check(storage: Storage = Depends(get_storage)) -> dict:
    """Health check endpoint that verifies database connectivity (no auth required)."""
    try:
        # Actually check database is accessible
        sources_count = len(storage.get_all_sources())
        return {
            "success": True,
            "message": "Service healthy",
            "data": {
                "service": "prismis-api",
                "database": "connected",
                "sources": sources_count,
            },
        }
    except Exception as e:
        # Let the exception handler format it consistently
        raise _server_error("Health check failed", e) from e


@app.post("/api/prune", dependencies=[Depends(verify_api_key)])
async def prune_unprioritized(
    days: int | None = None,
    storage: Storage = Depends(get_storage),
) -> dict:
    """Prune (delete) unprioritized content items.

    Args:
        days: Optional age filter - only delete items older than this many days
        storage: Storage instance injected by FastAPI

    Returns:
        JSON response with count of deleted items
    """
    try:
        # First get the count for user information
        count = storage.count_unprioritized(days)

        if count == 0:
            return {
                "success": True,
                "message": "No unprioritized items to prune",
                "data": {
                    "deleted": 0,
                    "days_filter": days,
                },
            }

        # Perform the deletion
        deleted = storage.delete_unprioritized(days)

        # Build appropriate message
        if days:
            message = f"Pruned {deleted} unprioritized items older than {days} days"
        else:
            message = f"Pruned {deleted} unprioritized items"

        return {
            "success": True,
            "message": message,
            "data": {
                "deleted": deleted,
                "days_filter": days,
            },
        }

    except Exception as e:
        raise _server_error("Failed to prune items", e) from e


@app.get("/api/prune/count", dependencies=[Depends(verify_api_key)])
async def count_unprioritized(
    days: int | None = None,
    storage: Storage = Depends(get_storage),
) -> dict:
    """Count unprioritized content items that would be pruned.

    Args:
        days: Optional age filter - only count items older than this many days
        storage: Storage instance injected by FastAPI

    Returns:
        JSON response with count of items that would be deleted
    """
    try:
        count = storage.count_unprioritized(days)

        # Build appropriate message
        if days:
            message = f"Found {count} unprioritized items older than {days} days"
        else:
            message = f"Found {count} unprioritized items"

        return {
            "success": True,
            "message": message,
            "data": {
                "count": count,
                "days_filter": days,
            },
        }

    except Exception as e:
        raise _server_error("Failed to count unprioritized items", e) from e


@app.post("/api/audio/briefings", dependencies=[Depends(verify_api_key)])
async def generate_audio_briefing(
    storage: Storage = Depends(get_storage),
    config: Config = Depends(get_config),
) -> dict:
    """Generate audio briefing from HIGH priority content.

    Creates a Jarvis-style audio briefing using lspeak TTS engine.
    Generation is blocking and takes 10-30 seconds depending on content.

    Args:
        storage: Storage instance injected by FastAPI
        config: Config instance injected by FastAPI

    Returns:
        JSON response with file path and metadata

    Raises:
        ValidationError: If no HIGH priority content available
        ServerError: If lspeak not installed or generation fails
    """
    try:
        # Generate daily report (this gets HIGH priority items)
        generator = ReportGenerator(storage)
        report = generator.generate_daily_report(hours=24)

        # Check if we have HIGH priority content
        if not report.high_priority:
            raise ValidationError(
                "No high priority content available for briefing. "
                "Add content sources or adjust prioritization context."
            )

        # Generate conversational script using LLM
        script_gen = AudioScriptGenerator(config)
        script = await asyncio.to_thread(script_gen.generate_script, report)

        # Set up output path
        import os
        from datetime import UTC, datetime

        # Use ~/.local/share/prismis/audio for output
        audio_dir = (
            Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
            / "prismis"
            / "audio"
        )
        audio_dir.mkdir(parents=True, exist_ok=True)

        # Date-based filename
        date_str = datetime.now().strftime("%Y-%m-%d")
        filename = f"briefing-{date_str}.mp3"
        output_path = audio_dir / filename

        # Generate audio using lspeak
        tts_engine = LspeakTTSEngine(
            provider=config.audio_provider, voice=config.audio_voice
        )
        await asyncio.to_thread(tts_engine.generate, script, output_path)

        return {
            "success": True,
            "message": f"Audio briefing generated: {filename}",
            "data": AudioBriefingResponse(
                file_path=str(output_path),
                filename=filename,
                duration_estimate="2-5 minutes",
                generated_at=datetime.now(UTC),
                provider=config.audio_provider,
                high_priority_count=len(report.high_priority),
            ).model_dump(mode="json"),
        }

    except ValidationError:
        raise  # Re-raise validation errors
    except RuntimeError as e:
        # Handle lspeak not found or generation failures
        error_msg = str(e)
        if "lspeak not found" in error_msg:
            raise ServerError(
                "lspeak is not installed. Install with: "
                "uv tool install git+https://github.com/nickpending/lspeak.git"
            ) from e
        else:
            raise _server_error("Audio generation failed", e) from e
    except Exception as e:
        raise _server_error("Failed to generate audio briefing", e) from e


@app.get("/api/archive/status", dependencies=[Depends(verify_api_key)])
async def archive_status(
    storage: Storage = Depends(get_storage),
    config: Config = Depends(get_config),
) -> dict:
    """Get archival status and statistics.

    Args:
        storage: Storage instance injected by FastAPI
        config: Config instance injected by FastAPI

    Returns:
        JSON response with archival configuration and item counts: active_items
        counts every stored unarchived row, listed_items the unarchived rows the
        lists show
    """
    try:
        total = storage.count_active() + storage.count_archived()
        archived = storage.count_archived()
        active = storage.count_active()
        listed = storage.count_listed()

        return {
            "success": True,
            "message": "Archival status retrieved",
            "data": {
                "enabled": config.archival_enabled,
                "total_items": total,
                "archived_items": archived,
                "active_items": active,
                "listed_items": listed,
                "windows": {
                    "high_read": config.archival_high_read,
                    "medium_unread": config.archival_medium_unread,
                    "medium_read": config.archival_medium_read,
                    "low_unread": config.archival_low_unread,
                    "low_read": config.archival_low_read,
                },
            },
        }

    except Exception as e:
        raise _server_error("Failed to get archival status", e) from e


@app.post("/api/context", dependencies=[Depends(verify_api_key)])
async def analyze_context(
    storage: Storage = Depends(get_storage),
    config: Config = Depends(get_config),
) -> dict:
    """Analyze flagged items and suggest topics for context.md.

    Uses LLM to analyze flagged content items and suggest new topics
    that should be added to the user's context.md file.

    Args:
        storage: Storage instance injected by FastAPI
        config: Config instance injected by FastAPI

    Returns:
        JSON response with suggested topics array

    Raises:
        ValidationError: If no flagged items available
        ServerError: If LLM analysis fails
    """
    try:
        # Get flagged items (limit to 50 for token efficiency). With the injection
        # check configured, only items checked and found clean reach the model.
        check_enabled = bool(config.llm_kind_service)
        flagged_items = storage.get_flagged_items(
            limit=50, checked_clean_only=check_enabled
        )

        if not flagged_items and check_enabled and storage.get_flagged_items(limit=1):
            raise ValidationError(
                "No upvoted item is both checked and clean: each is either not yet "
                "checked for instructions aimed at AI systems or flagged as holding "
                "them. Run 'prismis-cli analyze injection --upvoted' to check them."
            )
        if not flagged_items:
            raise ValidationError(
                "No items flagged for context analysis. "
                "Use 'i' key in TUI to flag interesting items first."
            )

        # Load current context.md content
        context_text = config.context

        # Initialize context analyzer with the config.toml service name
        analyzer = ContextAnalyzer(config.llm_light_service)

        # Analyze and get suggestions
        result = await asyncio.to_thread(
            analyzer.analyze_flagged_items, flagged_items, context_text
        )

        return {
            "success": True,
            "message": f"{len(result['suggested_topics'])} topics suggested",
            "data": result,
        }

    except ValidationError:
        raise  # Re-raise validation errors
    except Exception as e:
        raise _server_error("Failed to analyze context", e) from e


@app.get("/api/context/questions", dependencies=[Depends(verify_api_key)])
async def get_context_questions(
    storage: Storage = Depends(get_storage),
) -> dict:
    """The interest question set every item is asked: the latest one compiled from
    context.md's bullets, each question with its tier and verbatim source bullet,
    and the substantive question asked beside them.

    Returns:
        JSON response whose data is {context_hash, compiled_at, questions,
        substantive}, or null when no set has been compiled yet
    """
    try:
        latest = await asyncio.to_thread(storage.latest_interest_set)
    except Exception as e:
        raise _server_error("Failed to read the interest question set", e) from e
    if latest is None:
        return {
            "success": True,
            "message": "No interest question set has been compiled yet",
            "data": None,
        }
    return {
        "success": True,
        "message": f"{len(latest['questions'])} interest questions",
        "data": {**latest, "substantive": substantive_row()},
    }


@app.get("/api/statistics", dependencies=[Depends(verify_api_key)])
async def get_statistics(
    storage: Storage = Depends(get_storage),
) -> dict:
    """Get system-wide statistics.

    Returns comprehensive statistics about content, sources, and system state.

    Args:
        storage: Storage instance injected by FastAPI

    Returns:
        JSON response with statistics grouped by category
    """
    try:
        # Get all statistics in a single optimized query
        stats = storage.get_statistics()

        return {
            "success": True,
            "message": "Statistics retrieved successfully",
            "data": stats,
        }

    except Exception as e:
        raise _server_error("Failed to get statistics", e) from e


@app.get("/api/feedback/statistics", dependencies=[Depends(verify_api_key)])
async def get_feedback_statistics(
    since_days: int | None = Query(None, description="Limit to feedback within N days"),
    storage: Storage = Depends(get_storage),
) -> dict:
    """Get user feedback statistics aggregated by source and topic.

    Returns:
    - Overall vote totals
    - Per-source upvote/downvote counts and ratios
    - Topics extracted from upvoted/downvoted content

    Args:
        since_days: Optional limit to feedback within N days (None = all time)
        storage: Storage instance injected by FastAPI

    Returns:
        JSON response with aggregated feedback statistics
    """
    try:
        stats = storage.get_feedback_statistics(since_days=since_days)

        return {
            "success": True,
            "message": "Feedback statistics retrieved successfully",
            "data": stats,
        }

    except Exception as e:
        raise _server_error("Failed to get feedback statistics", e) from e


# Mount audio files directory


# Mounted unconditionally with check_dir=False: gating the mount on the directory
# existing at IMPORT time made the app's route table a property of the developer's disk
# — /audio existed on one machine and 404'd as an unknown path on another, and 13 test
# modules import this one at collection. StaticFiles resolves files per request, so the
# route is now deterministic while what it can serve still follows the live filesystem.
audio_dir = (
    Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
    / "prismis"
    / "audio"
)
app.mount(
    "/audio", StaticFiles(directory=str(audio_dir), check_dir=False), name="audio"
)

# Vendored browser scripts (marked, DOMPurify) the SPA loads with plain script tags.
# Registered before the SPA catch-all so an unknown /assets path is a 404, never index.html.
app.mount(
    "/assets",
    StaticFiles(directory=str(static_dir / "assets"), check_dir=False),
    name="assets",
)

# SPA catch-all routes (defined after all API routes)
if static_dir.exists():
    index_path = static_dir / "index.html"

    # Serve index.html for all GET requests to non-API, non-audio, non-assets paths
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        """Serve index.html for SPA client-side routing."""
        # Return 404 for API routes (check with and without leading slash)
        normalized_path = full_path.lstrip("/")
        if normalized_path.startswith(("api/", "audio/", "assets/")):
            raise HTTPException(status_code=404, detail="Not Found")
        # Serve index.html for SPA routes
        if index_path.exists():
            return FileResponse(index_path)
        raise HTTPException(status_code=404, detail="Not Found")

    # Return 404 for non-GET methods to non-API paths (instead of 405)
    @app.api_route(
        "/{full_path:path}",
        methods=["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    )
    async def catch_all_404(full_path: str) -> None:
        """Return 404 for non-GET requests to non-existent routes."""
        raise HTTPException(status_code=404, detail="Not Found")
