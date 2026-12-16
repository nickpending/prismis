"""Dump a story's composite user prompt exactly as writer.compose builds it."""
import json, sys
from pathlib import Path
from prismis_daemon.storage import Storage
from prismis_daemon.publisher import is_withheld
from prismis_daemon import writer

db = Storage(Path.home() / ".local/share/prismis/prismis.db")
out = Path(sys.argv[1])
for sid in sys.argv[2:]:
    rows = db.story_rows(sid)
    lead = rows[0]
    members = [r for r in rows if not is_withheld(r.get("analysis"), check_enabled=True)]
    face = lead if members[0]["id"] == lead["id"] else members[0]
    kept, copies = writer._dedupe(members)
    missing = [m["id"] for m in kept if not isinstance((m.get("analysis") or {}).get("extract"), dict)]
    rendered = writer._render(kept, copies) if not missing else ""
    sources = {m.get("source_name") or "" for m in members}
    user = (
        f"This story arrived {len(members)} times from {len(sources)} sources. "
        f"Below are the extracts of all {len(kept)} distinct items (exact copies are "
        f"folded into the item they copy, named in also_posted_by).\n\n{rendered}\n\n"
        "Write the story entry."
    )
    (out / f"{sid}.json").write_text(json.dumps({
        "story_id": sid, "rung": lead.get("rung"), "title": face.get("title") or "",
        "members": len(members), "kept": len(kept), "missing_extracts": missing,
        "user": user, "composite": (lead.get("analysis") or {}).get("composite"),
    }, indent=1))
    print(sid, lead.get("rung"), len(members), len(kept), len(missing), len(user))
