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

Fetch (daemon/src/prismis_daemon/hackernews.py, fetchers/rss.py). fetch_discussion already reads the story item; HNDiscussion gains score and comments (the item's score and descendants, each an int or None), set from that read with no extra request. RSSFetcher.fetch_content, for an entry whose comments link names item hn_id, stores analysis.metrics.hn_item_id = hn_id (a digit string) beside the author; add_hn_discussion also returns the read's score and num_comments, which the fetch stores in the same metrics (where Reddit keeps them) only when the read completed, so a failed read stores the id and no counts. Read (storage.py). _member_links builds an HN discussion_url only from metrics.hn_item_id (https://news.ycombinator.com/item?id=<id>), for any feed; the content scan, the find_story_id import and HN_FEED_HOST leave storage.py, and the existing count reader gives score and comments. Refetch (refetch.py). _reextract_item reads metrics.hn_item_id to decide the row is an HN story and which one, and a re-read discussion's score and num_comments replace the row's in metrics. Backfill (new hn_backfill.py, and a backfill-hn command in __main__.py beside refetch, with --dry-run). A pre-change HN-feed row's item id is taken by one rule, in order: the row's own url when it is an HN item page (an Ask, Tell, Show or Launch HN self post, hackernews.story_id over the url); else the item id of the feed entry's own Comments anchor in the stored content (<a href="https://news.ycombinator.com/item?id=N">Comments</a>, which the feed's fallback description carries); else, for a member of an open written story, Algolia's HN search by its url (restrictSearchableAttributes=url, tags=story), a hit matching only when its url equals the row's url exactly and its objectID is all digits, the one created latest at or before the row's fetched_at, with none reported not found. Never an item link found elsewhere in the content: a self post's text and an appended discussion cite other threads and comments. Rows are rows of a source whose url host is news.ycombinator.com or hnrss.org. Repair, in the same run: a row whose stored hn_item_id differs from the id its url or Comments anchor gives is re-stamped to that id and its score and num_comments removed; a row holding an id that neither its url nor its anchor confirms, and that equals the first item link in its content (the shape the first backfill stamped), has that item read once: kept when the item is a story whose url equals the row's url, otherwise its hn_item_id, score and num_comments are removed, and an open-story member among them is then searched. Every open-story HN member that holds an id and neither score nor num_comments is read once from HN's Firebase item API for score and descendants. Requests go through deadline_session with a budget per request, as fetch_discussion's do. Writes touch only $.metrics.hn_item_id, $.metrics.score and $.metrics.num_comments (json_set to stamp or count, json_remove to clear), every other analysis key kept, and a stamp never replaces an id unless the repair's rule names the replacement. --dry-run reports the stamp, re-stamp, verify, search and item-read counts and makes no request and no write; a run reports rows stamped (by url, by anchor), found by search, re-stamped (each with its old and new id), cleared (each with its old id), given counts and not found, naming each not found, re-stamped and cleared row.

Acts on the cause: The cause is that no stored field names a row's HN item. The fetch now stores the id it already reads from the comments link, with the counts from the story item it already fetches, and every reader (members_of, refetch) reads that field instead of guessing from text or a feed host, so a mirror row is recognized and a cited thread never is; the backfill writes the same field into rows fetched before the change. The backfill takes a pre-change row's id only from a source that names that row's own item, its url or its feed Comments anchor, so a cited thread or comment is never taken, and repairs the rows the first run stamped from such a citation.

## Size

Net product lines: +90

- extends `daemon/src/prismis_daemon/hackernews.py`
- extends `daemon/src/prismis_daemon/fetchers/rss.py`
- extends `daemon/src/prismis_daemon/storage.py`
- extends `daemon/src/prismis_daemon/refetch.py`
- extends `daemon/src/prismis_daemon/__main__.py`
- extends `daemon/src/prismis_daemon/hn_backfill.py`

## Commitments

- The fetch stores the HN item id as analysis.metrics.hn_item_id (a digit string), and score and num_comments from the story item's score and descendants, in the same metrics where Reddit keeps score and num_comments; fetch_discussion returns them from the story item it already reads, with no extra request.
- A failed story-item read stores the item id and no counts, so a failed read is never shown as zero engagement.
- members_of reads the HN discussion only from the stored hn_item_id; the content scan and HN_FEED_HOST leave storage.py, and the existing count reader gives the engagement.
- refetch reads the stored hn_item_id to decide that a row is an HN story and which one; a re-read discussion refreshes its score and num_comments.
- Tests replay HN and Algolia exchanges from vcrpy cassettes (http_cassette) and use real Storage and SQLite; only the LLM is mocked.
- API.md's discussion_url wording, the storage and refetch docstrings, the hackernews module docstring and docs/architecture/components.md's daemon command list state the stored id as the one source.
- A pre-change HN-feed row's item id comes from its own url when that is an HN item page, else from the feed entry's Comments anchor in its content, else, for an open-story member, from Algolia's HN search; never from another item link in its content.
- A search hit matches only when its url equals the row's url exactly and its objectID is all digits; among several, the one created latest at or before the row's fetched_at wins; with none, the row is reported not found.
- backfill-hn repairs the first run's stamps: a stored id that differs from the row's url or anchor id is re-stamped to it with its counts removed; a stored id no url or anchor confirms and equal to the first item link in the content is kept only when its item is a story whose url equals the row's, else removed with its counts; each re-stamp and removal is reported with the old id.
- backfill-hn is one daemon command with --dry-run, makes only free HTTP requests (HN's Firebase item API and Algolia's HN search) through a deadline-bounded session, writes and removes only the metrics keys hn_item_id, score and num_comments, keeps every other analysis key, retries a failed count read on the next run, and reports what it found, changed and could not.

## Sacrifices

- A Hacker News row's score and comment count are its story item's at fetch time (or at the backfill), never refreshed, as Reddit's score and num_comments already are. (12984 of 12984 HN-feed rows on the production database)
- An HN-feed row outside any open written story gets its item id from the link its content holds and no score or comment count; one whose content holds no item link gets neither, so it shows no HN discussion, as it shows none today. (11631 of 12928 HN-feed rows outside open written stories)
- An open story's HN member whose URL Algolia's HN search does not find, or finds only after its fetch, keeps no HN discussion or engagement; the backfill names each one. (56 of 58 HN-feed members of open written stories)
- A first-run stamp the repair keeps after reading its item is read again on every later backfill-hn run, since nothing records that it was checked. (15 of 198 stamped HN-feed rows without the feed's Comments anchor)

## Risk

If Algolia matches a URL to the wrong submission (a resubmission created before the fetch that is not the front-page one), the member's SOURCES line links that submission's thread and counts; the exact-url and latest-before-fetch rule bounds it, and the report names every id it found by search so a wrong one can be checked. If Algolia's search is down or rate-limits, the run reports those rows not found and a rerun picks them up, since only rows without an id are selected. A stored id the repair keeps after reading its item (a story whose url equals the row's) is read again on every later run, since nothing records that it was checked; the first run's measurement puts that at 15 rows (docs/work/hn-metrics/walks/stamp-ambiguity.txt).

## Licensed by

docs/adr/adr-006-story-depth.md:32
