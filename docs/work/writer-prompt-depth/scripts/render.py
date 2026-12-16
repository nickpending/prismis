"""Render the experiment's old and new entries TUI-style, side by side, in one markdown file."""
from __future__ import annotations

import html
import json
import sys
import textwrap
from pathlib import Path

WIDTH = 64
LABELS = {
    "counterintuitive": "Counterintuitive",
    "buried_lede": "Buried lede",
    "so_what": "So what",
    "pushback": "Pushback",
    "where_sources_disagree": "Where sources disagree",
}


def wrap(text: str, indent: str = "  ", hang: str | None = None) -> list[str]:
    hang = indent if hang is None else hang
    return textwrap.wrap(" ".join(text.split()), WIDTH, initial_indent=indent,
                         subsequent_indent=hang) or [indent]


def section(name: str, lines: list[str]) -> list[str]:
    return ["", f"▸ {name}", "", *lines] if lines else []


def tui(run: dict) -> str:
    c = run["composite"]
    if c is None:
        return f"(no entry: {run['error']})"
    head = wrap(c["headline"], "● ", "  ")
    srcs = run["members"]
    head += [f"{run['lead_source']} • composite · written from {run['kept']} "
             f"source{'s' if run['kept'] != 1 else ''}", "─" * WIDTH]
    out = list(head)
    out += section("SUMMARY", wrap(c["summary"]))
    if c.get("body"):
        body: list[str] = []
        for s in c["body"]:
            body += ["", f"  ▹ {s['title']}", ""]
            for i, para in enumerate(p for p in s["text"].split("\n\n") if p.strip()):
                body += ([""] if i else []) + wrap(para)
        out += section("READING", body[1:])
    out += section("KEY POINTS", [l for p in c["key_points"] for l in wrap(p, "  ◆ ", "    ")])
    lenses = c.get("deep_synthesis") or {}
    ds: list[str] = []
    for key, label in LABELS.items():
        if lenses.get(key):
            ds += ([""] if ds else []) + wrap(f"{label}: {lenses[key]}")
    out += section("DEEP SYNTHESIS", ds)
    out += section("CONFIRMED vs REPORTED", [
        l for cl in c["confirmed_vs_reported"]
        for l in wrap(f"[{cl['status']}] {cl['claim']} ({cl['by']})", "  ◆ ", "    ")])
    q: list[str] = []
    for quote in c["quotes"]:
        q += ([""] if q else []) + wrap(f"“{quote['text']}”") + [f"    — {quote['source']}"]
    out += section("QUOTES", q)
    out += section("LINKS", [l for u in c["links"] for l in wrap(u, "  - ", "    ")])
    out += section("TOOLS", [f"  - {t}" for t in c["tools"]])
    return "\n".join(out)


def words(c: dict | None) -> int:
    if not c:
        return 0
    texts = [c["headline"], c["summary"], *c["key_points"], *(c.get("deep_synthesis") or {}).values(),
             *(x["claim"] for x in c["confirmed_vs_reported"]), *(s["text"] for s in c.get("body") or [])]
    return sum(len(t.split()) for t in texts)


def side_by_side(old: dict, new: dict) -> str:
    cell = 'style="vertical-align:top"'
    return (f"<table>\n<tr><th>OLD prompt (deployed)</th><th>NEW prompt</th></tr>\n<tr>"
            f"<td {cell}><pre>{html.escape(tui(old))}</pre></td>"
            f"<td {cell}><pre>{html.escape(tui(new))}</pre></td></tr>\n</table>")


def stats(run: dict) -> str:
    parts = []
    for call in run["calls"]:
        if "check" in call:
            parts.append(f"check {call['check']}: {call.get('missing') or call.get('note') or 'clean'}".strip())
            continue
        u = call.get("usage") or {}
        tok = u.get("tokens", "cut")
        parts.append(f"{tok} in {call['seconds']} s, ${call['cost']:.6f}")
    return f"{len(run['calls'])} call(s): " + "; ".join(parts)


if __name__ == "__main__":
    runs = Path(sys.argv[1])
    for sid in sys.argv[2:]:
        old = json.loads((runs / f"{sid}-old.json").read_text())
        new = json.loads((runs / f"{sid}-new.json").read_text())
        print(f"OLD {stats(old)}; {words(old['composite'])} words")
        print(f"NEW {stats(new)}; {words(new['composite'])} words")
        print(side_by_side(old, new))
