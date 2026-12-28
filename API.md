# Prismis API Documentation

Local-first content intelligence API for managing RSS feeds, Reddit, YouTube, and other content sources with semantic prioritization.

## Base URL

```
http://localhost:8989
```

The daemon binds `127.0.0.1` by default. Set `host = "0.0.0.0"` under `[api]` in the config to
serve it to your LAN.

## Authentication

All API endpoints (except `/health`) require an API key header:

```http
X-API-Key: your-api-key-from-config
```

Get your API key from `~/.config/prismis/config.toml`, where the daemon generates it on first run:

```toml
[api]
key = "prismis-..."
```

## Interactive Documentation

FastAPI provides auto-generated interactive docs:

- **Swagger UI**: http://localhost:8989/docs
- **ReDoc**: http://localhost:8989/redoc

## Linking to an Item

The web view at `/` opens one item's detail panel when its URL carries the item's id in the
fragment:

```
http://localhost:8989/#item=123e4567-e89b-12d3-a456-426614174000
```

- The panel opens at load, and on a later change to the fragment in an open page. It loads the
  item through [Get Entry Detail](#get-entry-detail); an id no item has shows the panel's
  load-failure state.
- The id must be the item's canonical lowercase UUID, the `id` the API returns. Anything else,
  uppercase or carrying extra characters included, is ignored: no panel opens and no request
  is sent.
- The link carries no API key. The page uses the key stored in the browser, and asks for one
  first when none is stored, then opens the item.
- The id travels in the fragment, so it is never sent to the daemon or written to its access log.
- Closing the panel removes the fragment without adding a history entry, so a reload shows the
  feed.

## Common Response Format

All endpoints return JSON with this structure:

```json
{
  "success": true,
  "message": "Operation completed",
  "data": { ... }
}
```

Error responses:

```json
{
  "success": false,
  "message": "Error description",
  "error_code": "RESOURCE_NOT_FOUND"
}
```

## Status Codes

- `200` - Success
- `201` - Created
- `400` - Bad Request
- `403` - Forbidden (missing/invalid API key)
- `404` - Not Found
- `422` - Validation Error
- `500` - Server Error

---

## Endpoints

### Health Check

**`GET /health`**

Check daemon health and database connectivity. No authentication required.

**Response:**
```json
{
  "status": "healthy",
  "database": "connected"
}
```

---

## Sources Management

### Create Source

**`POST /api/sources`**

Add a new content source (RSS feed, Reddit subreddit, YouTube channel).

**Request Body:**
```json
{
  "url": "https://example.com/feed.xml",
  "type": "rss",
  "name": "My Blog",
  "naughty": false
}
```

**Parameters:**
- `url` (string, required): Source URL
- `type` (string, required): One of: `rss`, `reddit`, `youtube`, `file`
- `name` (string, optional): Display name for the source; derived from the URL when absent
- `naughty` (boolean, optional, default `false`): Send a browser user-agent instead of
  prismis's own identifier on every request for this source — the validation request
  made here, the feed or file GET, and each article extraction. For a site that answers
  prismis with HTTP 403. Reddit's API and the YouTube lookup are not affected.

**Response:**
```json
{
  "success": true,
  "message": "Source added successfully",
  "data": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "url": "https://example.com/feed.xml",
    "type": "rss",
    "name": "My Blog",
    "naughty": false
  }
}
```

---

### List Sources

**`GET /api/sources`**

Get all configured sources.

**Response:**
```json
{
  "success": true,
  "data": {
    "sources": [
      {
        "id": "550e8400-e29b-41d4-a716-446655440000",
        "url": "https://example.com/feed.xml",
        "type": "rss",
        "name": "My Blog",
        "active": true,
        "last_fetched": "2024-01-15T11:00:00+00:00",
        "error_count": 0,
        "last_error": null,
        "naughty": false,
        "standing": "strong",
        "record": {"led": 4, "up": 3, "down": 1}
      }
    ],
    "total": 1
  }
}
```

`naughty` is `true` for a source fetched with a browser user-agent (see Create Source).
`standing` is `"demoted"`, `"strong"` or `null` (see Set Source Standing). `record` is the
stories the source led onto rung 1 or 2 (HIGH or MEDIUM) created in the last 90 days
(`led`), and the up and down votes on them.

---

### Update Source

**`PATCH /api/sources/{source_id}`**

Update a source's name, URL and/or naughty flag. Every field is optional; a field left
out keeps its stored value, so a rename leaves `naughty` as it was.

**Request Body:**
```json
{
  "name": "Updated Name",
  "url": "https://new-url.com/feed.xml",
  "naughty": true
}
```

**Parameters:**
- `name` (string, optional): New display name
- `url` (string, optional): New URL, validated before it is stored (with the browser
  user-agent when the source is, or is being, marked `naughty`)
- `type` (string, optional): The source's type; the stored type when absent
- `naughty` (boolean, optional): Set or clear the browser user-agent flag

**Response:**
```json
{
  "success": true,
  "message": "Source updated successfully",
  "data": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "name": "Updated Name",
    "naughty": true
  }
}
```

---

### Delete Source

**`DELETE /api/sources/{source_id}`**

Remove a source and all its content (favorited items preserved).

**Query Parameters:**
- `keep_favorited` (boolean, default: true): Preserve favorited content

**Response:**
```json
{
  "success": true,
  "message": "Source deleted, 3 favorited items preserved"
}
```

---

### Set Source Standing

**`PATCH /api/sources/{source_id}/standing`**

Set how a source counts on the story ladder. A demoted source's rows never lift a story,
a new item joins a story only by matching one of its rows from a source not demoted, and a
story whose every row is from demoted sources is folded away and takes no new item. A strong source lifts a
lone High match to rung 1 and a story matching no interest to rung 3. The next cycle's
ladder pass re-ranks every open story holding its rows.

**Request Body:**
```json
{
  "standing": "demoted"
}
```

**Parameters:**
- `standing` (string or null, required): `"demoted"`, `"strong"`, or `null` to unmark
  the source. Any other value answers 422.

**Response:**
```json
{
  "success": true,
  "message": "Source standing set successfully",
  "data": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "standing": "demoted"
  }
}
```

An unknown source answers 404.

---

### Pause Source

**`PATCH /api/sources/{source_id}/pause`**

Temporarily stop fetching from this source.

**Response:**
```json
{
  "success": true,
  "message": "Source paused"
}
```

---

### Resume Source

**`PATCH /api/sources/{source_id}/resume`**

Resume fetching from a paused source.

**Response:**
```json
{
  "success": true,
  "message": "Source resumed"
}
```

---

## Content Entries

### List Entries

**`GET /api/entries`**

Get content items with filtering, one per story. A story is the copies of one news story from
however many sources carried it; its first arrival leads it and is the only one listed, at rung
NULL or 1-3. Its other copies, and items the end-of-cycle grouping pass has not placed in a story
yet, are not listed: `GET /api/entries/{content_id}/members` lists a story's copies. The response
is streamed item by item.

**Query Parameters:**
- `priority` (string, optional): Filter by priority. Single value (`high`) or comma-separated
  (`high,medium,low`)
- `kind` (string, optional): Filter by kind(s), single or comma-separated; an unknown kind
  returns a 422 naming the valid kinds (see `GET /api/kinds`)
- `unread_only` (boolean, default: false): Only unread items
- `include_archived` (boolean, default: false): Include archived items
- `interesting_override` (boolean, optional): Filter by the interesting-override flag
- `since` (ISO 8601 timestamp, optional): Only items new after this time: a lead the ladder
  raised into rung 1 or 2 is new from its `surfaced_at`, every other item from its `fetched_at`
- `since_hours` (integer 1–720, optional): Only items new in the last N hours, by the same time
- `changed_since` (ISO 8601 timestamp, optional): Only items whose row changed after this
  time (fetched, re-scored, voted, read, archived); the marker a syncing client advances from
  the `updated_at` of the rows it receives
- `source` (string, optional): Filter by source name (case-insensitive substring)
- `sort_by` (string, default: `priority`): `priority`, `date` or `unread`. `priority` groups
  items high, medium, low, then unprioritized, and orders each group newest first; no count of
  sources or interests ranks an item. `date` orders every item newest first, and `unread` puts
  unread items before read ones, each newest first. Newest is by `surfaced_at` when set, else
  `published_at`
- `limit` (integer 1–10000, default: 50): Max items to return
- `view` (string, default: `full`): `full` returns every field including `content` and the whole
  `analysis`; `list` omits `content` and cuts `analysis` to the keys a list needs
- `compact` (boolean, default: false): Compact format for LLM consumption. Each item carries only
  `id`, `title`, `display_title`, `url`, `priority`, `kind`, `title_only`, `title_only_reason`,
  `published_at`, `surfaced_at`, `source_name`, `summary`, `duplicate_count` and
  `duplicate_sources`; every other field
  (including `read`, `favorited`, `content` and `analysis`) is absent, not defaulted

**Response** (`view=list`):
```json
{
  "success": true,
  "message": "Retrieved 1 content items",
  "data": {
    "items": [
      {
        "id": "123e4567-e89b-12d3-a456-426614174000",
        "source_id": "550e8400-e29b-41d4-a716-446655440000",
        "source_name": "My Blog",
        "source_type": "rss",
        "external_id": "https://example.com/article",
        "title": "Understanding CRDTs",
        "url": "https://example.com/article",
        "summary": "Conflict-free replicated data types...",
        "analysis": {
          "kind": "analysis",
          "matched_interests": ["distributed systems"],
          "story": {
            "members": ["123e4567-e89b-12d3-a456-426614174000", "9b2f1c3e-5d6a-4e7b-8c9d-0e1f2a3b4c5d"],
            "sources": ["My Blog", "Hacker News"],
            "source_count": 2
          }
        },
        "priority": "high",
        "kind": "analysis",
        "title_only": false,
        "title_only_reason": null,
        "has_deep_extraction": false,
        "has_composite": true,
        "published_at": "2024-01-15T09:00:00Z",
        "fetched_at": "2024-01-15T10:30:00Z",
        "surfaced_at": "2024-01-17T08:00:00+00:00",
        "read": false,
        "favorited": false,
        "interesting_override": false,
        "user_feedback": null,
        "notes": null,
        "archived_at": null,
        "created_at": null,
        "updated_at": null,
        "relevance_score": null,
        "duplicate_count": 2,
        "duplicate_sources": ["My Blog", "Hacker News"],
        "story_source_types": ["reddit", "rss"]
      }
    ],
    "total": 1,
    "query": null,
    "filters_applied": {"priority": "high", "sort_by": "priority", "limit": 1}
  }
}
```

`filters_applied` echoes every filter parameter, including the ones left at their defaults; it is
shortened here. `surfaced_at` is when the ladder last raised the item's story into rung 1 or 2
from a lower rung, which also returns the item to unread; it is null for an item never raised,
including one first ranked there. `relevance_score` is set only by search. `duplicate_count` and
`duplicate_sources` come from the story record in `analysis.story` on every read: the number of
the story's members, the rows `GET /api/entries/{id}/members` lists, and the names of its distinct
feeds, a link cross-posted to several subreddits counted once. A story with one member has a count
of 1 and null sources. Two items that only share a
title are separate stories. `has_composite` says whether the item's story is written: its
`summary` is then the story's summary, written from every source, and `analysis.composite` holds
the whole entry in the layout (see Write Entry's Story). `has_deep_extraction` marks an item extracted before
story writing replaced the deep pass.

`story_source_types` is an additive field of the `list` and `full` views: the sorted, distinct
source types (`rss`, `reddit`, `youtube`, `file`) of the story's members whose source is not
demoted, read from the members and the sources' current standing at each request, so a standing
change shows at once. It is `[]` when every member is from a demoted source, and null in compact
form. A daemon older than the field does not send it; a client then falls back to the item's own
`source_type`.

---

### Available Kinds

**`GET /api/kinds`**

Get the kinds actually present among non-archived content, so a client can build a
kind filter from what has actually been classified rather than a second hardcoded
copy of the ten kinds declared in `kind_classifier.KINDS` (used by the web UI, which
has no database of its own -- the TUI solves the same problem locally).

**Query Parameters:**
- `since_hours` (integer, optional, 1-720): Hours to look back, the same
  convenience parameter `GET /api/entries` takes, over the same time (`surfaced_at`
  when set, else `fetched_at`). If omitted, considers all non-archived content.

**Response:**
```json
{
  "success": true,
  "message": "Retrieved 3 kind(s)",
  "data": {
    "kinds": ["news", "release", "tutorial"],
    "since_hours": null
  }
}
```

An empty `kinds` list means no non-archived content in the window carries a kind --
not an error.

---

### Version

**`GET /api/version`**

The running daemon's version, shown in the web UI header. Requires the API key;
`/health` deliberately carries no version because it is unauthenticated.

**Response:**
```json
{
  "success": true,
  "message": "Version retrieved",
  "data": {
    "version": "0.3.3"
  }
}
```

---

### Drift Check

**`GET /api/drift`**

The latest drift check. Each daemon cycle compares the share of the laddered stories
led in the last 24 hours that the ladder folded away on rung 4 with the median of the
28 daily shares before it, and flags when the share is at least `[drift] threshold`
(default 0.20) above or below that median. While flagged, the check keeps the baseline
it flagged with and clears only when the share comes back within half the threshold of
that baseline. Requires the API key.

`measure` names what the check measured: `rung4_share` (`window_items` laddered stories,
`window_null` of them on rung 4), or `null_priority` on a check stored before the
ladder (`window_items` listed items, `window_null` of them with no priority). A check
of another measure neither pins nor baselines a new one.

`data` is `null` before the first check has run.

**Response:**
```json
{
  "success": true,
  "message": "Drift check retrieved",
  "data": {
    "id": 412,
    "checked_at": "2026-10-04T12:00:00+00:00",
    "window_items": 93,
    "window_null": 75,
    "share": 0.806,
    "baseline": 0.552,
    "baseline_windows": 28,
    "deviation": 0.254,
    "threshold": 0.2,
    "flagged": true,
    "reason": null,
    "measure": "rung4_share"
  }
}
```

A check that did not judge (fewer than 20 items in the window, or fewer than 14
qualifying daily windows of history) has `flagged: false`, `deviation: null`, and a
`reason` naming the minimum that was not met.

---

### Model Services

**`GET /api/services`**

Each configured model service's circuit breaker, read from the daemon's own breaker
registry, and the plain warning lines every surface prints for a model provider out of
credit or rate-limited. Requires the API key.

`data.services` lists one entry per service name, in role order (light, kind, compile,
condense, composite), with every role that names it. `state` is `closed`, `open` or
`half_open`; `opened_at` and `recovery_in_seconds` are `null` for a breaker that has never
opened. `provider` names the service's provider from its base URL's hostname alone:
`OpenRouter`, `Anthropic` or `OpenAI` for those domains and their subdomains, `Local model
server` for `localhost` or any loopback address (127.0.0.0/8, `::1`, or an IPv4-mapped
127.x address), the hostname itself for any other host, and `Unknown provider`
for none. `paused` says what the service's roles stop while its breaker is not closed. A
service's API key, base URL and model are never served.

`data.warnings` holds one line per provider with a breaker not closed, in order of the
provider's first service: who is out of credit or rate-limited, when it is tried again (the
soonest of its services, in minutes rounded up, or `retrying now`), and what is paused. It
is an empty list while every breaker is closed. Clients print each line as it is.

**Response:**
```json
{
  "success": true,
  "message": "1 of 2 service(s) not closed",
  "data": {
    "services": [
      {
        "name": "openrouter",
        "roles": ["light"],
        "state": "closed",
        "failure_count": 0,
        "opened_at": null,
        "recovery_in_seconds": null,
        "provider": "OpenRouter",
        "paused": "summaries"
      },
      {
        "name": "kind",
        "roles": ["kind"],
        "state": "open",
        "failure_count": 3,
        "opened_at": "2026-12-13T09:00:00.123456",
        "recovery_in_seconds": 3540,
        "provider": "OpenRouter",
        "paused": "grouping, interest, content-type and injection checks"
      }
    ],
    "warnings": [
      "OpenRouter out of credit or rate-limited, retrying in 59 min — grouping, interest, content-type and injection checks paused"
    ]
  }
}
```

---

### Update Entry Status

**`PATCH /api/entries/{content_id}`**

Mark entry as read, favorite, or flag for context analysis.

**Request Body:**
```json
{
  "read": true,
  "favorited": false,
  "interesting_override": true
}
```

**Parameters:**
- `read` (boolean, optional): Mark as read/unread
- `favorited` (boolean, optional): Favorite/unfavorite
- `interesting_override` (boolean, optional): Flag for context analysis

**Response:**
```json
{
  "success": true,
  "message": "Content updated",
  "data": {
    "entry": { ... }
  }
}
```

---

### Get Entry Detail

**`GET /api/entries/{content_id}`**

Get entry with AI-generated summary, and its `layout` (see Write Entry's Story), labelled
`story`, `pre-story` or `withheld`.

**Response:**
```json
{
  "success": true,
  "message": "Entry retrieved successfully",
  "data": {
    "id": "123e4567-e89b-12d3-a456-426614174000",
    "title": "Understanding CRDTs",
    "summary": "AI-generated summary...",
    "priority": "high",
    "read": false,
    "favorited": false,
    "layout": {"title": "Understanding CRDTs", "composite": false, "label": "pre-story"}
  }
}
```

---

### List Story Members

**`GET /api/entries/{content_id}/members`**

List the story an entry belongs to: its lead first, then its other copies by `fetched_at`. An
entry not yet placed in a story is listed alone. An unknown id returns 404. A request without the
API key is refused with 403 and no row, like every `/api/entries` route.

Each member carries where it can be read and how it was received: `article_url` (a Reddit link
post's target, else its own `url`), `discussion_url` (a Reddit post's own thread when it differs
from the article; for a Hacker News story, from whichever feed it came, the item page of the
item id stored in its metrics (`hn_item_id`), the one source of an HN discussion; else null, a row
whose text only cites an HN item link included), and `comments`, `score` and `views` from its
stored metrics, each an integer or null. A Hacker News story's `score` and `comments` are its
points and comment count when it was fetched, or when `prismis-daemon backfill-hn` read them;
null when no completed read gave them, never 0 in their place.

**Response:**
```json
{
  "success": true,
  "message": "Retrieved 2 story members",
  "data": {
    "items": [
      {
        "id": "123e4567-e89b-12d3-a456-426614174000",
        "title": "Understanding CRDTs",
        "url": "https://example.com/article",
        "source_name": "My Blog",
        "source_type": "rss",
        "fetched_at": "2024-01-15T10:30:00+00:00",
        "lead": true,
        "article_url": "https://example.com/article",
        "discussion_url": null,
        "comments": null,
        "score": null,
        "views": null
      },
      {
        "id": "9b2f1c3e-5d6a-4e7b-8c9d-0e1f2a3b4c5d",
        "title": "Understanding CRDTs (discussion)",
        "url": "https://news.ycombinator.com/item?id=1",
        "source_name": "Hacker News",
        "source_type": "rss",
        "fetched_at": "2024-01-15T11:02:00+00:00",
        "lead": false,
        "article_url": "https://news.ycombinator.com/item?id=1",
        "discussion_url": null,
        "comments": null,
        "score": null,
        "views": null
      }
    ]
  }
}
```

---

### Get Raw Entry

**`GET /api/entries/{content_id}/raw`**

Get full original content (no AI summary).

**Response:**
```json
{
  "success": true,
  "data": {
    "entry": {
      "id": "123e4567-e89b-12d3-a456-426614174000",
      "title": "Understanding CRDTs",
      "content": "Full article text...",
      "url": "https://example.com/article"
    }
  }
}
```

---

### Write Entry's Story

**`POST /api/entries/{content_id}/extract`**

Write the story an entry belongs to now, rather than when the ladder places it on rung 1, 2 or
3, and return it. The condense service condenses each of the story's sources and the composite
service writes its one entry in the layout, stored on the story's lead: `analysis.composite`,
and its summary as `summary`.
A story of one is written from its one article. Idempotent: an entry whose story is written,
whether the entry leads it or is one of its copies, returns the stored story with no model call,
and an entry extracted before story writing returns its `deep_extraction` the same way. Two
requests for the same entry at once write it once.

**Response:**
```json
{
  "success": true,
  "message": "Story written",
  "data": {
    "composite": {
      "headline": "CRDTs merge without coordination",
      "summary": "Conflict-free replicated data types let replicas merge edits...",
      "body": [
        {"title": "What CRDTs are", "text": "Replicas converge without a central server..."},
        {"title": "What Automerge 3 changes", "text": "Automerge 3 ships the new sync protocol..."}
      ],
      "deep_synthesis": {
        "counterintuitive": "The post's benchmark covers only text documents...",
        "so_what": "Offline-first editors can drop their sync server..."
      },
      "quotes": [{"text": "Replicas converge by construction.", "source": "My Blog"}],
      "links": [{"title": "CRDT resources", "url": "https://crdt.tech"}],
      "tools": ["Automerge"],
      "members": ["123e4567-e89b-12d3-a456-426614174000"],
      "model": "deepseek/deepseek-v4.1-flash-1214",
      "written_at": "2024-01-15T10:31:00+00:00",
      "version": 3
    },
    "summary": "Conflict-free replicated data types let replicas merge edits..."
  }
}
```

`body` is the story retold in titled sections, each `{title, text}` of plain prose paragraphs.
`deep_synthesis` is present only for a story whose lead is on rung 1 or 2. It holds the lenses the
writer filled, in this order: `counterintuitive`, `buried_lede`, `so_what`, `pushback`, and
`where_sources_disagree`, which is asked only of a story of more than one source. An empty lens is
left out. `links` holds at most 8 links the sources' text gives, each `{title, url}`, never a
source's own URL. `version` is the layout version, 3. A story written before version 3 is
rewritten once by a cycle: a version-2 composite from its sources' stored extracts, an older
one from fresh extracts. Until then it returns its older composite: a version-2 one holds
`key_points`, `confirmed_vs_reported` ({claim, status, by}) and string `links` in place of
`body` and titled links; one written before the layout holds `headline`, `quotes`, `urls`,
`tools`, `members`, `model` and `written_at`, with `summary` its headline, a blank line and its
prose.

`GET /api/entries/{content_id}?include=content` returns the entry's `layout`, the sections every
surface renders: `title`, `composite`, `summary`, `story`, `deep_synthesis`, `quotes`, `links`,
`tools` and `sources`. `story` is a list of `{title, text}` sections: a written story's body; a
version-2 composite's key points and claims as sections titled "Key points" and "Confirmed vs
reported"; an item from before story writing, its reading summary under its own headings, its
insights first in a section titled "Insights". Its `deep_synthesis` is a string: a lens object
becomes one `**Label:** text` paragraph per lens, in the order above, separated by a blank line.
Its `links` are `{title, url}`, never the entry's own URL; a link stored without a title is
titled by its host and path. `sources` lists the story's members as the members endpoint does,
lead first: `id`, `source_name`, `source_type`, `title`, `article_url`, `discussion_url`,
`comments`, `score` and `views`. `label` says what kind of item it is, as each search hit's
`label` does: `story`, `pre-story` or `withheld`. A withheld entry opened by id keeps its text.

An unknown id returns 404. An entry not yet placed in a story, or whose every row is flagged for
text addressed to an AI reader or not yet checked for it, returns 422 and calls no model. An open
circuit breaker on a writer service returns 503 with `data.reason` `circuit_open`; a failed
write returns 500 and keeps the story's old entry. A story regrouped or removed while it is being
written returns 409 and stores nothing; asking again writes the story as it now stands.

---

## Search

### Semantic Search

**`GET /api/search`**

Search content using semantic similarity (embeddings). Results are ranked by
`relevance_score`: 80% semantic match, 10% priority and 10% source authority.

**Query Parameters:**
- `q` (string, required): Search query
- `limit` (integer 1–50, default: 20): Max results
- `min_score` (number 0.0–1.0, default: 0.1): Minimum `relevance_score`; the default filters
  near-zero noise, and `0.0` disables the filter
- `source` (string, optional): Filter by source name (case-insensitive substring)
- `author` (string, optional): Filter by author (case-insensitive substring of
  `analysis.metrics.author`). Reddit posts carry their poster's username, and RSS items
  fetched from now on carry their entry's authors, or for an Atom entry that names none,
  the feed's. Items without an author (YouTube, file sources, RSS items stored before
  authors were captured, and RSS entries that name no author) never match. Constrains the
  KNN candidate query like `kind`, and combines with `source` and `kind`.
- `compact` (boolean, default: false): Compact format for LLM consumption. Each item carries only
  `id`, `title`, `display_title`, `url`, `priority`, `kind`, `title_only`, `title_only_reason`,
  `relevance_score`, `label`, `published_at`, `surfaced_at`, `source_name` and `summary`; every
  other field (including `read`, `favorited`, `content` and `analysis`) is absent, not defaulted
- `kind` (string, optional): Filter by kind(s). Single value (`release`) or
  comma-separated (`release,question`), from the ten kinds declared in
  `kind_classifier.KINDS`. An unknown kind returns a 422 naming the valid kinds --
  the same validation `GET /api/entries` applies. Constrains the underlying KNN
  candidate query itself, so a filter on anything outside the nearest 100 matches
  still finds them rather than filtering an already-limited pool.

**Response:**
```json
{
  "success": true,
  "message": "Found 1 results for 'distributed systems'",
  "data": {
    "items": [
      {
        "id": "123e4567-e89b-12d3-a456-426614174000",
        "title": "Understanding CRDTs",
        "url": "https://example.com/article",
        "source_name": "My Blog",
        "summary": "Conflict-free replicated data types...",
        "priority": "high",
        "kind": "analysis",
        "title_only": false,
        "title_only_reason": null,
        "published_at": "2024-01-15T09:00:00Z",
        "relevance_score": 0.87,
        "label": "pre-story"
      }
    ],
    "total": 1,
    "query": "distributed systems",
    "filters_applied": {"limit": 20, "min_score": 0.1, "source": null, "kind": null, "author": null, "compact": false}
  }
}
```

Each item carries the same fields as `GET /api/entries`; the example shows a few. Read the score
from `relevance_score`. Search returns one item per story, its lead, scored with the best
similarity of any of the story's copies.

Each item's `label`, in full and compact form, says what kind of item it is, read from what the
pipeline stored on it: `story` for a lead with a written story; `withheld`, with the injection
check configured, for an item flagged for text addressed to an AI reader, or one the current
pipeline stored but never checked, or whose check is malformed; and `pre-story` for every other
item, including one stored before the injection check that was never checked. A withheld hit
carries no text: its `title` is `""` and its `display_title`, `summary`, `content` and `analysis`
are null, while its `id`, `url`, `source_name`, `priority`, `kind`, `relevance_score` and dates
still name it. Opening it with `GET /api/entries/{content_id}` returns its text.

---

## Content Pruning

### Prune Unprioritized

**`POST /api/prune`**

Delete unprioritized content (favorited and flagged items protected).

**Query Parameters:**
- `days` (integer, optional): Only delete items older than this many days

**Response:**
```json
{
  "success": true,
  "message": "Pruned 42 items",
  "data": {
    "deleted_count": 42
  }
}
```

**Protected from pruning:**
- Items with any priority (high/medium/low)
- Favorited items
- Items flagged with `interesting_override=true`

---

### Count Unprioritized

**`GET /api/prune/count`**

Preview how many items would be deleted by prune.

**Query Parameters:**
- `days` (integer, optional): Only count items older than this many days

**Response:**
```json
{
  "success": true,
  "data": {
    "count": 42
  }
}
```

---

## Context Assistant

### Analyze Flagged Items

**`POST /api/context`**

Analyze flagged items and suggest improvements to `context.md` using LLM.

Analyzes items you flagged with `interesting_override=true` to find gaps in your context topics.

**Response:**
```json
{
  "success": true,
  "data": {
    "suggested_topics": [
      {
        "topic": "Conflict-free replicated data types (CRDTs)",
        "section": "high",
        "action": "add",
        "existing_topic": null,
        "gap_analysis": "Multiple flagged articles about CRDTs, but no existing topic covers this",
        "rationale": "Captures distributed systems pattern missing from current topics"
      },
      {
        "topic": "Local-first software & offline sync",
        "section": "high",
        "action": "expand",
        "existing_topic": "Local-first software",
        "gap_analysis": "Existing topic too narrow, missed offline sync patterns",
        "rationale": "Broader coverage of local-first architecture"
      }
    ],
    "flagged_count": 5
  }
}
```

**Actions:**
- `add`: New topic area not currently covered
- `expand`: Existing topic too narrow
- `narrow`: Existing topic too broad
- `split`: One topic covering unrelated things

---

## Audio Briefings

### Generate Audio Briefing

**`POST /api/audio/briefings`**

Generate audio summary of unread high-priority items using TTS.

**Query Parameters:**
- `max_items` (integer, default: 10): Max items to include

**Response:**
```json
{
  "success": true,
  "data": {
    "audio_file": "/path/to/briefing.mp3",
    "duration_seconds": 180,
    "items_included": 7
  }
}
```

Requires audio provider configured in `config.toml`.

---

## Archive Status

### Get Archive Statistics

**`GET /api/archive/status`**

Get the archival settings and item counts.

**Response:**
```json
{
  "success": true,
  "message": "Archival status retrieved",
  "data": {
    "enabled": true,
    "total_items": 8400,
    "archived_items": 1250,
    "active_items": 7150,
    "listed_items": 380,
    "windows": {
      "high_read": 7,
      "medium_unread": 14,
      "medium_read": 7,
      "low_unread": 14,
      "low_read": 7
    }
  }
}
```

`active_items` counts every stored unarchived row, which is what archival acts on. `listed_items` counts the unarchived rows the lists show: story leads with a written composite, whatever their source (the `listed_leads` view). The two differ because old and unwritten rows stay stored and searchable but are listed nowhere. An older daemon omits `listed_items`. `windows` holds the configured archival windows in days (values above are examples).

---

## Error Codes

| Code | Description |
|------|-------------|
| `RESOURCE_NOT_FOUND` | Source/entry not found |
| `INVALID_SOURCE_TYPE` | Unsupported source type |
| `VALIDATION_ERROR` | Invalid request data |
| `DATABASE_ERROR` | Database operation failed |
| `AUTH_ERROR` | Missing or invalid API key |
| `LLM_ERROR` | LLM API call failed (context analysis) |

---

## Rate Limits

No rate limits - this is a local-only API.

---

## Building Clients

### Example: Python Client

```python
import requests

class PrismisClient:
    def __init__(self, api_key: str, base_url: str = "http://localhost:8989"):
        self.base_url = base_url
        self.headers = {"X-API-Key": api_key}

    def list_entries(self, priority: str = None, limit: int = 50):
        params = {"limit": limit}
        if priority:
            params["priority"] = priority

        response = requests.get(
            f"{self.base_url}/api/entries",
            headers=self.headers,
            params=params
        )
        return response.json()

    def mark_read(self, entry_id: str):
        response = requests.patch(
            f"{self.base_url}/api/entries/{entry_id}",
            headers=self.headers,
            json={"read": True}
        )
        return response.json()
```

### Example: JavaScript/TypeScript Client

```typescript
class PrismisClient {
  constructor(
    private apiKey: string,
    private baseUrl: string = 'http://localhost:8989'
  ) {}

  async listEntries(priority?: string, limit = 50) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (priority) params.set('priority', priority);

    const response = await fetch(
      `${this.baseUrl}/api/entries?${params}`,
      {
        headers: { 'X-API-Key': this.apiKey }
      }
    );
    return response.json();
  }

  async markRead(entryId: string) {
    const response = await fetch(
      `${this.baseUrl}/api/entries/${entryId}`,
      {
        method: 'PATCH',
        headers: {
          'X-API-Key': this.apiKey,
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({ read: true })
      }
    );
    return response.json();
  }
}
```

---

## Architecture Notes

**Daemon**: FastAPI service managing content sources, priorities, and LLM analysis

**Storage**: SQLite with full-text search and vector embeddings

**TUI**: Bubble Tea terminal interface (reference implementation)

**API-First**: Build any client - web, mobile, CLI, Raycast extension, etc.

---

## Version

`GET /api/version` returns the running daemon's version.
