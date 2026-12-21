"""Report generation for Prismis content."""

from datetime import datetime, timedelta, timezone
from typing import List, Optional, Dict, Any
from dataclasses import dataclass, field


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    """`value` with a timezone: a naive stored time is UTC. None stays None."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    """A stored ISO 8601 time, timezone-aware; None for a NULL cell."""
    return _aware(datetime.fromisoformat(value)) if value else None


@dataclass
class ContentSummary:
    """Summary of a single content item for reports."""

    title: str
    source_name: str
    url: str
    summary: str
    published_at: Optional[datetime]  # None: the feed gave no publication time
    priority: str
    analysis: Optional[Dict[str, Any]] = None
    # When the ladder last raised the item's story into rung 1 or 2; None: never.
    surfaced_at: Optional[datetime] = None

    def time_ago(self) -> str:
        """Get human-readable time since publication."""
        # Use timezone-aware datetime
        now = datetime.now(timezone.utc)
        pub_time = _aware(self.published_at)
        if pub_time is None:
            return "time unknown"
        delta = now - pub_time

        hours = int(delta.total_seconds() / 3600)
        if hours < 1:
            minutes = int(delta.total_seconds() / 60)
            return f"{minutes} minutes ago"
        elif hours < 24:
            return f"{hours} hour{'s' if hours != 1 else ''} ago"
        else:
            days = int(hours / 24)
            return f"{days} day{'s' if days != 1 else ''} ago"


@dataclass
class DailyReport:
    """Daily report containing prioritized content summaries."""

    generated_at: datetime
    period_hours: int
    high_priority: List[ContentSummary] = field(default_factory=list)
    medium_priority: List[ContentSummary] = field(default_factory=list)
    low_priority: List[ContentSummary] = field(default_factory=list)

    @property
    def total_items(self) -> int:
        """Total number of items in report."""
        return (
            len(self.high_priority) + len(self.medium_priority) + len(self.low_priority)
        )

    @property
    def top_sources(self) -> List[tuple[str, int]]:
        """Get top sources by item count."""
        source_counts: dict[str, int] = {}
        for item in self.high_priority + self.medium_priority + self.low_priority:
            source_counts[item.source_name] = source_counts.get(item.source_name, 0) + 1

        # Sort by count descending, take top 3
        from operator import itemgetter

        sorted_sources = sorted(source_counts.items(), key=itemgetter(1), reverse=True)
        return sorted_sources[:3]

    @property
    def key_themes(self) -> List[str]:
        """Extract key themes from high priority items."""
        # Simple keyword extraction from titles
        # In production, would use LLM or more sophisticated NLP
        themes = set()
        keywords = [
            "rust",
            "ai",
            "llm",
            "sqlite",
            "python",
            "javascript",
            "react",
            "database",
            "security",
            "performance",
        ]

        for item in self.high_priority:
            title_lower = item.title.lower()
            for keyword in keywords:
                if keyword in title_lower:
                    themes.add(keyword.upper())

        return list(themes)[:3]  # Top 3 themes


class ReportGenerator:
    """Generate reports from content data."""

    def __init__(self, storage):
        """Initialize with storage instance.

        Args:
            storage: Storage instance for database access
        """
        self.storage = storage

    def generate_daily_report(self, hours: int = 24) -> DailyReport:
        """Generate a daily report from recent content.

        Args:
            hours: Number of hours to look back (default 24)

        Returns:
            DailyReport with prioritized content
        """
        # Get content from last N hours
        since_dt = datetime.now(timezone.utc) - timedelta(hours=hours)
        items = self.storage.get_content_since(since=since_dt)

        # Group by priority
        high = []
        medium = []
        low = []

        for item in items:
            summary = ContentSummary(
                title=item["title"],
                source_name=item.get("source_name", "Unknown"),
                url=item["url"],
                summary=item.get("summary", ""),
                published_at=_parse_time(item["published_at"]),
                priority=item["priority"],
                analysis=item.get("analysis"),
                surfaced_at=_parse_time(item["surfaced_at"]),
            )

            if item["priority"] == "high":
                high.append(summary)
            elif item["priority"] == "medium":
                medium.append(summary)
            elif item["priority"] == "low":
                low.append(summary)

        return DailyReport(
            generated_at=datetime.now(timezone.utc),
            period_hours=hours,
            high_priority=high,
            medium_priority=medium,
            low_priority=low,
        )
