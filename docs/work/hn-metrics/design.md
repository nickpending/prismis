---
type: design
date: 2026-12-17
title: "Design: hn-metrics"
description: "Give every Hacker News member's SOURCES line its discussion page and its points and comments, whichever HN feed it came from, by storing the one fact that names an HN item, its id, together with its counts, so no reader guesses it from text."
purpose: "The recorded design of the hn-metrics work order, read by its plan and its builders."
producer: cli:shape
---

# Design: hn-metrics

## Purpose

Give every Hacker News member's SOURCES line its discussion page and its points and comments, whichever HN feed it came from, by storing the one fact that names an HN item, its id, together with its counts, so no reader guesses it from text.

## Form

Fetch (daemon/src/prismis_daemon/hackernews.py, fetchers/rss.py). fetch_discussion already reads the story item; HNDiscussion gains score and comments (the item's score and descendants, each an int or None), set from that read with no extra request. RSSFetcher.fetch_content, for an entry whose comments link names item hn_id, stores analysis.metrics.hn_item_id = hn_id (a digit string) beside the author; add_hn_discussion also returns the read's score and num_comments, which the fetch stores in the same metrics (where Reddit keeps them) only when the read completed, so a failed read stores the id and no counts. Read (storage.py). _member_links builds an HN discussion_url only from metrics.hn_item_id (https://news.ycombinator.com/item?id=<id>), for any feed; the content scan, the find_story_id import and HN_FEED_HOST leave storage.py, and the existing count reader gives score and comments. Refetch (refetch.py). _reextract_item reads metrics.hn_item_id to decide the row is an HN story and which one, and a re-read discussion's score and num_comments replace the row's in metrics. Backfill (new hn_backfill.py, and a backfill-hn command in __main__.py beside refetch, with --dry-run). It selects rows with no metrics.hn_item_id in two sets: every row of a source whose url host is news.ycombinator.com whose content holds its item link (stamped from find_story_id, no network); and every such HN-feed row that is a member of an open written story (lead unarchived, with a composite) and still lacks an id after the first set, looked up on Algolia's HN search by its url (restrictSearchableAttributes=url, tags=story). A hit matches only when its url equals the row's url exactly and its objectID is all digits; among several, the one created latest at or before the row's fetched_at; with none, the row is reported not found. Every open-story HN member that now holds an id is read once from HN's Firebase item API for score and descendants. Requests go through deadline_session with a budget per request, as fetch_discussion's do. Writes use json_set on $.metrics.hn_item_id, $.metrics.score and $.metrics.num_comments only, so every other analysis key is kept, and a row already holding hn_item_id is never selected, so a rerun changes nothing. --dry-run reports the stamp count, the search count and the item-read count and makes no request and no write; a run reports rows stamped, found by search, given counts and not found, naming each not found.

Acts on the cause: The cause is that no stored field names a row's HN item. The fetch now stores the id it already reads from the comments link, with the counts from the story item it already fetches, and every reader (members_of, refetch) reads that field instead of guessing from text or a feed host, so a mirror row is recognized and a cited thread never is; the backfill writes the same field into rows fetched before the change.

## Size

Net product lines: +230

- extends `daemon/src/prismis_daemon/hackernews.py`
- extends `daemon/src/prismis_daemon/fetchers/rss.py`
- replaces `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/refetch.py`
- extends `daemon/src/prismis_daemon/__main__.py`
- new `daemon/src/prismis_daemon/hn_backfill.py`: refetch selects unreadable rows and re-extracts and re-analyses them; this selects rows lacking an HN id, reads a search API refetch never reads, and writes three metrics keys with no extraction or LLM call. Shipped as a command rather than a one-off script so every install's database, the Mac's and a Homebrew user's, can run it after upgrading.

## Commitments

- The fetch stores the HN item id as analysis.metrics.hn_item_id (a digit string), and score and num_comments from the story item's score and descendants, in the same metrics where Reddit keeps score and num_comments; fetch_discussion returns them from the story item it already reads, with no extra request.
- A failed story-item read stores the item id and no counts, so a failed read is never shown as zero engagement.
- members_of reads the HN discussion only from the stored hn_item_id; the content scan and HN_FEED_HOST leave storage.py, and the existing count reader gives the engagement.
- refetch reads the stored hn_item_id to decide that a row is an HN story and which one; a re-read discussion refreshes its score and num_comments.
- backfill-hn is one daemon command with --dry-run, makes only free HTTP requests (HN's Firebase item API and Algolia's HN search), through a deadline-bounded session as fetch_discussion does, writes only the metrics keys hn_item_id, score and num_comments and keeps every other analysis key, is idempotent, and reports what it found and what it could not.
- A search hit matches only when its url equals the row's url exactly and its objectID is all digits; among several, the one created latest at or before the row's fetched_at wins; with none, the row is reported not found.
- Tests replay HN and Algolia exchanges from vcrpy cassettes (http_cassette) and use real Storage and SQLite; only the LLM is mocked.
- API.md's discussion_url wording, the storage and refetch docstrings, the hackernews module docstring and docs/architecture/components.md's daemon command list state the stored id as the one source.

## Sacrifices

- A Hacker News row's score and comment count are its story item's at fetch time (or at the backfill), never refreshed, as Reddit's score and num_comments already are. (12984 of 12984 HN-feed rows on the production database)
- An HN-feed row outside any open written story gets its item id from the link its content holds and no score or comment count; one whose content holds no item link gets neither, so it shows no HN discussion, as it shows none today. (12927 of 12984 HN-feed rows on the production database)
- An open story's HN member whose URL Algolia's HN search does not find, or finds only after its fetch, keeps no HN discussion or engagement; the backfill names each one. (51 of 57 HN-feed members of open written stories)

## Risk

If Algolia matches a URL to the wrong submission (a resubmission created before the fetch that is not the front-page one), the member's SOURCES line links that submission's thread and counts; the exact-url and latest-before-fetch rule bounds it, and the report names every id it found by search so a wrong one can be checked. If Algolia's search is down or rate-limits, the run reports those rows not found and a rerun picks them up, since only rows without an id are selected.

## Licensed by

docs/adr/adr-006-story-depth.md:32
