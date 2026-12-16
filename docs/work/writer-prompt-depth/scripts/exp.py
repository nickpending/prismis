"""Old vs new composite prompt on the deployed writer service, from stored extracts.

Old arm: writer.compose as deployed. New arm: the same pipeline (one grounding
retry, name and marker cuts, quote/link/tool checks) with newprompt's system and
schema, deep synthesis on every rung, and a body whose text the checks also read.
Nothing is stored; events go to XDG_DATA_HOME, which the caller points at scratch.
"""

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv(Path.home() / ".config/prismis/.env")

import newprompt  # noqa: E402
from prismis_daemon import writer
from prismis_daemon.publisher import is_withheld
from prismis_daemon.storage import Storage

CAP_USD = 0.45
NEW_MAX_TOKENS = 32_000  # runs/ and runs2/ used 16_000; runs3/ (new3) used 32_000
SERVICE = "prismis-composite"

calls: list[dict[str, Any]] = []
_real = writer.call_llm_with_circuit_breaker


def _recording(*args: Any, **kwargs: Any) -> Any:
    spent = sum(c["cost"] or 0 for c in calls)
    if spent > CAP_USD:
        raise RuntimeError(f"experiment cap: ${spent:.6f} spent")
    started = time.monotonic()
    try:
        result = _real(*args, **kwargs)
    except writer.ReplyCut as e:
        calls.append({"arm": ARM, "story": STORY, "cost": e.result.cost, "cut": True,
                      "tokens": getattr(e.result, "usage", None), "model": e.result.model,
                      "seconds": round(time.monotonic() - started, 1)})
        raise
    calls.append({"arm": ARM, "story": STORY, "cost": result.cost, "cut": False,
                  "model": result.model, "max_tokens": kwargs.get("max_tokens"),
                  "seconds": round(time.monotonic() - started, 1),
                  "usage": {k: v for k, v in vars(result).items() if k not in ("text",)}})
    return result


writer.call_llm_with_circuit_breaker = _recording
_real_names = writer._ungrounded_names
_real_note = writer._layout_note


def _names(texts, source):
    found = _real_names(texts, source)
    calls.append({"arm": ARM, "story": STORY, "cost": 0, "check": "names", "missing": found})
    return found


def _note(reply):
    note = _real_note(reply)
    calls.append({"arm": ARM, "story": STORY, "cost": 0, "check": "note", "note": note,
                  "headline_chars": len(reply["headline"])})
    return note


writer._ungrounded_names = _names
writer._layout_note = _note
ARM = STORY = ""


def _texts(reply: dict[str, Any]) -> list[str]:
    return writer._layout_texts(reply) + [
        t for s in reply["body"] for t in (s["title"], s["text"])
    ]


def _valid(parsed: dict[str, Any], multi: bool) -> dict[str, Any]:
    layout = writer._valid_layout(parsed, 1, multi)
    body = writer._objects(parsed.get("body"), "body", {"title": str, "text": str})
    return {**layout, "body": body}


def compose_new(members, kept, copies, spend, now, *, title):
    """writer.compose with the new prompt; the same checks, the body included."""
    rendered = writer._render(kept, copies)
    sources = {m.get("source_name") or "" for m in members}
    user = (
        f"This story arrived {len(members)} times from {len(sources)} sources. "
        f"Below are the extracts of all {len(kept)} distinct items (exact copies are "
        f"folded into the item they copy, named in also_posted_by).\n\n{rendered}\n\n"
        "Write the story entry."
    )
    full = "\n".join(writer._ground_text(m) for m in members)
    multi = len(kept) > 1
    reply, model, missing, _ = writer._checked_call(
        SERVICE,
        newprompt.system(multi),
        user,
        writer.COMPOSITE_ACTION,
        schema=newprompt.schema(multi, writer._lens_keys(multi)),
        max_tokens=NEW_MAX_TOKENS,
        thinking=writer.COMPOSITE_THINKING,
        spend=spend,
        validate=lambda parsed: _valid(parsed, multi),
        names_in=_texts,
        source=full,
        note_in=writer._layout_note,
    )

    def cut(text: str) -> str:
        return writer._without_names(text, missing, writer.UNVERIFIED_NUMBER)

    def grounded_by(by: str) -> bool:
        return writer.UNVERIFIED_NUMBER not in by and not any(
            name in writer._name_runs(by) for name in missing
        )

    own = set().union(*(writer._urls_of(m) for m in members))
    quotes = []
    for quote in reply["quotes"]:
        n = quote["source"]
        if not 1 <= n <= len(kept):
            continue
        cited = [kept[n - 1], *copies.get(kept[n - 1]["id"], [])]
        if writer._ws(quote["text"]) and any(
            writer._ws(quote["text"]) in writer._ws(c.get("content") or "") for c in cited
        ):
            quotes.append({"text": quote["text"], "source": kept[n - 1].get("source_name") or ""})
    headline = "" if writer.UNVERIFIED_NUMBER in reply["headline"] else cut(reply["headline"])
    body = [
        {"title": s["title"], "text": "\n\n".join(p for p in (cut(x) for x in s["text"].split("\n\n")) if p)}
        for s in reply["body"]
    ]
    return {
        "headline": writer._bounded_headline(headline or title),
        "raw_headline": reply["headline"],
        "summary": cut(reply["summary"]),
        "body": [s for s in body if s["text"].strip()],
        "key_points": [p for p in map(cut, reply["key_points"]) if p],
        "deep_synthesis": {k: cut(v) for k, v in reply["deep_synthesis"].items() if cut(v).strip()},
        "confirmed_vs_reported": [
            {**c, "claim": cut(c["claim"])}
            for c in reply["confirmed_vs_reported"]
            if grounded_by(c["by"]) and cut(c["claim"])
        ],
        "quotes": quotes,
        "quotes_offered": len(reply["quotes"]),
        "links": writer._unique_urls(
            [u for u in reply["links"] if u in rendered and u in full and writer._norm_url(u) not in own]
        )[: writer.MAX_LINKS],
        "tools": [t for t in reply["tools"] if writer._squash(t) and writer._squash(t) in writer._squash(full)],
        "missing_names": missing,
        "model": model,
    }


def main() -> None:
    global ARM, STORY
    out = Path(sys.argv[1])
    arms = sys.argv[2].split(",")
    db = Storage(Path.home() / ".local/share/prismis/prismis.db")
    now = datetime.now(UTC)
    for sid in sys.argv[3:]:
        rows = db.story_rows(sid)
        lead = rows[0]
        members = [r for r in rows if not is_withheld(r.get("analysis"), check_enabled=True)]
        face = lead if members[0]["id"] == lead["id"] else members[0]
        kept, copies = writer._dedupe(members)
        meta = {"story_id": sid, "rung": lead.get("rung"), "members": len(members),
                "kept": len(kept), "sources": sorted({m.get("source_name") or "" for m in members}),
                "lead_source": face.get("source_name"), "lead_title": face.get("title")}
        for arm in arms:
            ARM, STORY = arm, sid
            spend = writer._Spend()
            try:
                if arm == "old":
                    _, composite = writer.compose(members, kept, copies, SERVICE, spend, now,
                                                  rung=lead.get("rung"), title=face.get("title") or "")
                else:
                    composite = compose_new(members, kept, copies, spend, now, title=face.get("title") or "")
                error = None
            except Exception as e:  # noqa: BLE001 - an experiment records every failure
                composite, error = None, f"{type(e).__name__}: {e}"
            path = out / f"{sid[:8]}-{arm}.json"
            path.write_text(json.dumps({**meta, "arm": arm, "cost_usd": spend.cost_usd,
                                        "error": error, "composite": composite,
                                        "calls": [c for c in calls if c["arm"] == arm and c["story"] == sid]},
                                       indent=1, ensure_ascii=False, default=str))
            print(sid[:8], arm, f"${spend.cost_usd:.6f}", error or "ok", flush=True)
    print("total", f"${sum(c['cost'] or 0 for c in calls):.6f}")


if __name__ == "__main__":
    main()
