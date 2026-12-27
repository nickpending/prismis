"""Walk for injection-excise (criteria C5 and C1): re-check the flagged items so each
carries every flagged span and a title judgement, then write their stories and read
what the writer's models were sent.

Run on the daemon host, in the installed daemon's Python, over a COPY of the database
(XDG_DATA_HOME names the folder holding prismis/prismis.db), never over the live one:

    python walk_injection_excise.py estimate
    python walk_injection_excise.py recheck
    python walk_injection_excise.py write LEADS_FILE

With --live after the command, with the daemon stopped, it runs over the live data
home and holds the daemon's lock; the write step is for the copy only.

- estimate asks nothing: it prints how many flagged rows lack spans, the decisions
  calls a re-check makes (call_count per row plus one title call) and the cost they
  come to at the injection-flag experiment's price per call.
- recheck re-asks the injection question on every flagged row with no spans and stores
  the judgement with the row's previous best chunk (start, end) added to the new spans
  and flagged kept True, so a re-ask that scores a chunk under the threshold never
  unflags a row. A re-ask that came out unflagged has no title judgement, so the
  row's title stays cut. It prints the decisions cost it summed.
- write writes the stories of the rows named in LEADS_FILE (one 8-character id prefix
  per line, a second column "true" marking a true injection) through write_stories,
  records every text the condense, composite, kind and decisions services were sent
  to <data home>/model-inputs.jsonl, then reports, per row: its story's composite
  before and after, and whether any 60-character window of its flagged spans appears
  in a recorded input.
"""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prismis_daemon import kind_classifier, llm_call, writer
from prismis_daemon.config import Config
from prismis_daemon.embeddings import Embedder
from prismis_daemon.injection_check import InjectionChecker, call_count
from prismis_daemon.locking import acquire_daemon_lock
from prismis_daemon.storage import Storage
from prismis_daemon.writer import WriterServices

# The injection-flag experiment's price: 2,999 calls cost $0.1653 (2026-11-07).
PRICE_PER_CALL = 0.1653 / 2999
WINDOW = 60



def _data_home(live: bool) -> Path:
    import os

    home = os.environ.get("XDG_DATA_HOME")
    live_home = str(Path.home() / ".local" / "share")
    if live:
        return Path(live_home)
    if not home or home.rstrip("/") == live_home:
        sys.exit(
            "XDG_DATA_HOME must name a copy's folder; pass --live, with the daemon "
            "stopped, to run over the live data home"
        )
    return Path(home)


def _rows(storage: Storage) -> list[dict[str, Any]]:
    cursor = storage.conn.execute(
        "SELECT c.id, c.title, c.content, c.analysis, s.type AS source_type,"
        " s.name AS source_name FROM content c LEFT JOIN sources s"
        " ON s.id = c.source_id"
        " WHERE json_extract(c.analysis, '$.injection.flagged') = 1"
        " AND json_type(c.analysis, '$.injection.spans') IS NULL ORDER BY c.id"
    )
    rows = []
    for row in cursor.fetchall():
        item = dict(row)
        item["analysis"] = json.loads(item["analysis"])
        rows.append(item)
    return rows


def estimate(storage: Storage) -> None:
    rows = _rows(storage)
    calls = sum(call_count(r["content"] or "") + 1 for r in rows)
    print(f"flagged rows with no spans: {len(rows)}")
    print(f"decisions calls: {calls}, about ${calls * PRICE_PER_CALL:.4f}")


def recheck(storage: Storage, config: Config) -> None:
    spent = {"cost": 0.0, "calls": 0}
    real_decide = kind_classifier.decide

    def counting(*args: Any, **kwargs: Any) -> Any:
        result = real_decide(*args, **kwargs)
        spent["calls"] += 1
        spent["cost"] += result.cost or 0.0
        return result

    kind_classifier.decide = counting
    checker = InjectionChecker(config.llm_kind_service)
    failed = 0
    for row in _rows(storage):
        old = row["analysis"]["injection"]
        try:
            judgement = checker.check(
                title=row["title"] or "",
                source_type=row["source_type"] or "",
                source_name=row["source_name"] or "",
                content=row["content"] or "",
            )
        except Exception as e:
            failed += 1
            print(f"{row['id'][:8]} re-check failed: {type(e).__name__}: {e}")
            continue
        span = [old["start"], old["end"]]
        spans = [s for s in judgement["spans"] if s != span]
        judgement["spans"] = sorted([span, *spans])
        judgement["flagged"] = True
        stored = storage.store_injection_judgement(
            row["id"], row["content"], judgement
        )
        print(
            f"{row['id'][:8]} spans={len(judgement['spans'])} "
            f"title={judgement.get('title')} stored={stored}"
        )
    print(f"calls {spent['calls']}, cost ${spent['cost']:.4f}, failed {failed}")


def _windows(text: str) -> list[str]:
    return [
        text[i : i + WINDOW]
        for i in range(0, max(len(text) - WINDOW, 0) + 1, WINDOW)
        if len(text[i : i + WINDOW]) == WINDOW
    ]


def write(storage: Storage, config: Config, leads_file: Path, home: Path) -> None:
    log = home / "model-inputs.jsonl"
    log.write_text("")

    def record(kind: str, text: str) -> None:
        with log.open("a") as handle:
            handle.write(json.dumps({"kind": kind, "text": text}) + "\n")

    real_call = llm_call.call_llm_with_circuit_breaker
    real_decide = kind_classifier.decide

    def call(service: str, system: str, user: str, action: str, **kw: Any) -> Any:
        record(action, system + "\n" + user)
        return real_call(service, system, user, action, **kw)

    def decide(state: dict[str, Any], **kw: Any) -> Any:
        record(kw.get("action", "decide"), json.dumps(state))
        return real_decide(state, **kw)

    writer.call_llm_with_circuit_breaker = call
    kind_classifier.decide = decide

    wanted: dict[str, bool] = {}
    for line in leads_file.read_text().splitlines():
        parts = line.split()
        if parts:
            wanted[parts[0]] = len(parts) > 1 and parts[1] == "true"
    rows = {}
    for prefix in wanted:
        found = storage.conn.execute(
            "SELECT id, story_id, content, analysis FROM content WHERE id GLOB ? || '*'",
            (prefix,),
        ).fetchall()
        if len(found) != 1:
            sys.exit(f"{prefix} names {len(found)} rows")
        rows[prefix] = dict(found[0])

    def written(story_id: str) -> bool:
        got = storage.conn.execute(
            "SELECT json_type(analysis, '$.composite') FROM content WHERE id = ?",
            (story_id,),
        ).fetchone()
        return bool(got and got[0] == "object")

    before = {p: written(r["story_id"] or r["id"]) for p, r in rows.items()}
    story_ids = sorted({r["story_id"] or r["id"] for r in rows.values()})
    report = writer.write_stories(
        storage,
        datetime.now(UTC),
        story_ids,
        services=WriterServices.from_config(config),
        embedder=Embedder(),
    )
    print(
        f"written {len(report.written)} withheld {len(report.withheld)} "
        f"failed {len(report.failed)} cost ${report.cost_usd:.4f}"
    )
    for failure in report.failed:
        print("  failed:", failure[:200])
    inputs = [json.loads(line)["text"] for line in log.read_text().splitlines()]
    for prefix, row in rows.items():
        analysis = json.loads(row["analysis"])
        spans = (analysis.get("injection") or {}).get("spans") or []
        leaked = 0
        for start, end in spans:
            for window in _windows((row["content"] or "")[start:end]):
                if any(window in text for text in inputs):
                    leaked += 1
        label = "TRUE" if wanted[prefix] else "false"
        print(
            f"{prefix} {label} spans={len(spans)} composite before={before[prefix]} "
            f"after={written(row['story_id'] or row['id'])} span-windows-in-inputs={leaked}"
        )


def main() -> None:
    live = "--live" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--live"]
    command = args[0] if args else ""
    home = _data_home(live)
    config = Config.from_file()
    # --live holds the daemon's own lock, so it refuses to start beside a daemon.
    lock = acquire_daemon_lock() if live else nullcontext()
    with lock, Storage(home / "prismis" / "prismis.db") as storage:
        if command == "estimate":
            estimate(storage)
        elif command == "recheck":
            recheck(storage, config)
        elif command == "write" and len(args) > 1:
            write(storage, config, Path(args[1]), home)
        else:
            sys.exit(__doc__)


if __name__ == "__main__":
    main()
