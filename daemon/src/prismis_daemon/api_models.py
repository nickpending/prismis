"""Pydantic models for REST API requests and responses."""

from datetime import datetime
from typing import Any, Literal, overload

from pydantic import BaseModel, Field, field_serializer, field_validator


@overload
def _rfc3339(v: datetime) -> str: ...
@overload
def _rfc3339(v: None) -> None: ...
@overload
def _rfc3339(v: datetime | None) -> str | None: ...
def _rfc3339(v: datetime | None) -> str | None:
    return None if v is None else v.isoformat()


SourceType = Literal["rss", "reddit", "youtube", "file"]

_NAUGHTY_DESCRIPTION = (
    "Send a browser user-agent instead of prismis's own identifier on every "
    "request for this source (feed, articles, validation)"
)


def _clean_url(v: str) -> str:
    """Basic URL validation and cleanup."""
    v = v.strip()
    if not v:
        raise ValueError("URL cannot be empty")
    return v


class SourceRequest(BaseModel):
    """Request model for adding a content source."""

    url: str = Field(..., description="URL of the content source")
    type: SourceType = Field(..., description="Type of source")
    name: str | None = Field(None, description="Optional custom name for the source")
    # default= by keyword: type checkers read only that spelling as optional, and a
    # client that predates the field must still construct the request.
    naughty: bool = Field(default=False, description=_NAUGHTY_DESCRIPTION)

    @field_validator("url", mode="before")
    def validate_url(cls, v: str) -> str:
        """Basic URL validation and cleanup."""
        return _clean_url(v)


class SourceUpdateRequest(BaseModel):
    """Request model for updating a content source: every field is optional, and a
    field left out keeps its stored value."""

    url: str | None = Field(None, description="New URL of the content source")
    type: SourceType | None = Field(
        None, description="Type of source; the stored type when absent"
    )
    name: str | None = Field(None, description="New name for the source")
    naughty: bool | None = Field(None, description=_NAUGHTY_DESCRIPTION)

    @field_validator("url", mode="before")
    def validate_url(cls, v: str | None) -> str | None:
        """Basic URL validation and cleanup, when a URL is sent."""
        return None if v is None else _clean_url(v)


class APIResponse(BaseModel):
    """Standard API response format."""

    success: bool = Field(..., description="Whether the operation succeeded")
    message: str = Field(..., description="Human-readable message")
    data: dict[str, Any] | None = Field(None, description="Response data if any")


# A source's standing for the ladder: the operator's flag on it, or null when unmarked.
SourceStanding = Literal["demoted", "strong"]

_STANDING_DESCRIPTION = (
    "The operator's flag for the ladder: 'demoted' never lifts a story and admits no "
    "copy to one, 'strong' lifts a lone High match to rung 1 and an unmatched story to "
    "rung 3; null when unmarked"
)


class SourceStandingRequest(BaseModel):
    """Request model for setting a source's standing; null unmarks it."""

    standing: SourceStanding | None = Field(..., description=_STANDING_DESCRIPTION)


class SourceRecord(BaseModel):
    """What a source's stories did over the last 90 days: the stories it led onto
    rung 1 or 2, and the up and down votes on them."""

    led: int = Field(0, description="Stories it led created within 90 days at rung 1-2")
    up: int = Field(0, description="Upvotes on those stories")
    down: int = Field(0, description="Downvotes on those stories")


class SourceResponse(BaseModel):
    """Response model for a single source."""

    id: str = Field(..., description="Source UUID")
    url: str = Field(..., description="Source URL")
    type: str = Field(..., description="Source type")
    name: str | None = Field(None, description="Source name")
    active: bool = Field(..., description="Whether source is active")
    last_fetched: datetime | None = Field(None, description="Last fetch timestamp")
    error_count: int = Field(0, description="Number of consecutive errors")
    last_error: str | None = Field(None, description="Last error message")
    naughty: bool = Field(default=False, description=_NAUGHTY_DESCRIPTION)
    health: Literal["healthy", "broken", "empty", "dormant"] | None = Field(
        default=None, description="Stored health; null until first classified"
    )
    attention: bool = Field(
        default=False,
        description="The source is active, flagged broken, empty or dormant, and not kept",
    )
    entries_served: int | None = Field(
        default=None,
        description="Entries the last successful fetch served; null when unknown",
    )
    newest_item_at: datetime | None = Field(
        default=None, description="Newest item time the daemon has seen"
    )
    next_fetch_at: datetime | None = Field(
        default=None,
        description="Earliest next fetch of a failing source; null: every cycle",
    )
    kept_health: str | None = Field(
        default=None, description="The health the operator kept"
    )
    kept_at: datetime | None = Field(default=None, description="When it was kept")
    created_at: datetime | None = Field(
        default=None, description="When the source was added"
    )
    standing: SourceStanding | None = Field(
        default=None, description=_STANDING_DESCRIPTION
    )
    record: SourceRecord = Field(
        default_factory=lambda: SourceRecord(led=0, up=0, down=0),
        description="Its stories on rung 1-2 over the last 90 days and their votes",
    )

    @field_serializer(
        "last_fetched", "newest_item_at", "next_fetch_at", "kept_at", "created_at"
    )
    def _serialize_datetimes(self, v: datetime | None) -> str | None:
        return _rfc3339(v)


class SourceListResponse(BaseModel):
    """Response model for list of sources."""

    sources: list[SourceResponse] = Field(..., description="List of sources")
    total: int = Field(..., description="Total number of sources")


class ContentUpdateRequest(BaseModel):
    """Request model for updating content properties."""

    read: bool | None = Field(None, description="Mark as read/unread")
    favorited: bool | None = Field(None, description="Mark as favorite/unfavorite")
    interesting_override: bool | None = Field(
        None, description="Flag for context analysis"
    )
    user_feedback: Literal["up", "down"] | None = Field(
        None,
        description="User feedback: 'up' for useful, 'down' for not useful, null to clear",
    )


class AudioBriefingResponse(BaseModel):
    """Response model for audio briefing generation."""

    file_path: str = Field(..., description="Path to generated audio file")
    filename: str = Field(..., description="Filename of generated audio")
    duration_estimate: str | None = Field(
        None, description="Estimated duration (e.g., '2-5 minutes')"
    )
    generated_at: datetime = Field(..., description="Generation timestamp")
    provider: str = Field(..., description="TTS provider used")
    high_priority_count: int = Field(..., description="Number of HIGH priority items")

    @field_serializer("generated_at")
    def _serialize_generated_at(self, v: datetime) -> str:
        return _rfc3339(v)


class ContentItemModel(BaseModel):
    """Per-item response model for content endpoints.

    INV-API-TS-1: every datetime field serializes through `_rfc3339` via
    `@field_serializer` decorators so consumers see RFC3339 with explicit
    timezone offsets (naive storage rows get a `Z` suffix; tz-aware values
    keep their `+HH:MM`).
    """

    id: str
    source_id: str | None = None
    source_name: str | None = None
    source_type: str | None = None
    external_id: str | None = None
    title: str
    # The title every surface lists and opens the item under: its written story's
    # headline, else its title (storage's DISPLAY_TITLE_SQL).
    display_title: str | None = None
    url: str
    content: str | None = None
    summary: str | None = None
    analysis: dict[str, Any] | None = None
    priority: str | None = None
    kind: str | None = None  # SC-5: mirrored from analysis.kind, like priority
    title_only: bool = False  # SC-6: mirrored from analysis.title_only, like kind
    title_only_reason: str | None = None  # mirrored from analysis.title_only_reason
    # True when analysis has deep_extraction; a list view reads this because it
    # carries no full analysis to look in. None means the path did not compute it
    # (compact entries), never "false".
    has_deep_extraction: bool | None = None
    # True when analysis has the story's written composite (writer.py), computed the
    # way has_deep_extraction is.
    has_composite: bool | None = None
    published_at: datetime | None = None
    fetched_at: datetime | None = None
    # A lead's: when the ladder last raised its story into rung 1 or 2; None for one it
    # never raised. The since window and the recency sorts read it before fetched_at
    # and published_at.
    surfaced_at: datetime | None = None
    read: bool = False
    favorited: bool = False
    interesting_override: bool = False
    user_feedback: str | None = None
    notes: str | None = None
    archived_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # Search-only fields (None for non-search paths)
    relevance_score: float | None = None
    # What kind of item a search hit is: story, pre-story or withheld (publisher's
    # item_label). An opened item carries its label on its layout instead.
    label: str | None = None
    # The story's member count and, when it has more than one member, its feeds' names,
    # read off the lead's analysis.story by GET /api/entries and GET
    # /api/entries/{content_id} (None on other paths)
    duplicate_count: int | None = None
    duplicate_sources: list[str] | None = None
    # The sorted distinct source types of the story's members whose source is not
    # demoted (storage's STORY_SOURCE_TYPES_SQL), read at list time by GET
    # /api/entries' list and full views. [] when every member is from a demoted source;
    # None on a path that did not compute it (compact entries, search, one entry).
    story_source_types: list[str] | None = None
    # The item's sections as every surface shows them (layout.py), served by GET
    # /api/entries/{content_id} only; None on every other path.
    layout: dict[str, Any] | None = None

    @field_serializer("published_at", "fetched_at", "surfaced_at", "archived_at")
    def _serialize_published_fetched_archived(self, v: datetime | None) -> str | None:
        return _rfc3339(v)

    @field_serializer("created_at", "updated_at")
    def _serialize_created_updated(self, v: datetime | None) -> str | None:
        return _rfc3339(v)


class StoryMemberModel(BaseModel):
    """One row of a story, as GET /api/entries/{content_id}/members lists it: where it
    can be read (article_url, discussion_url) and how it was received (comments, score,
    views), each None when the member has none (Storage.members_of).

    INV-API-TS-1: fetched_at serializes through `_rfc3339`.
    """

    id: str
    title: str
    url: str
    source_name: str | None = None
    source_type: str | None = None
    fetched_at: datetime | None = None
    lead: bool
    article_url: str | None = None
    discussion_url: str | None = None
    comments: int | None = None
    score: int | None = None
    views: int | None = None

    @field_serializer("fetched_at")
    def _serialize_fetched_at(self, v: datetime | None) -> str | None:
        return _rfc3339(v)


class ContentResponseData(BaseModel):
    """Data envelope for content list responses."""

    items: list[ContentItemModel]
    total: int
    query: str | None = None  # Only set by /api/search
    filters_applied: dict[str, Any] = Field(default_factory=dict)


class ContentResponse(BaseModel):
    """Response model for /api/entries and /api/search.

    INV-API-TS-4: every API list/detail endpoint that returns content data
    flows through this model (or a sibling model that applies `_rfc3339`
    via `@field_serializer`). No raw-dict pass-through on response paths
    that emit datetime fields.
    """

    success: bool
    message: str
    data: ContentResponseData
