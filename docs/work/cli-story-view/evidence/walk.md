# Walks C2, C4, C6, C7: the merged CLI against the merged API over a copy of the live database

These walks ran on merged main fcbcb09 (cli-story-view job 1) on 2026-12-13. The API was
`uvicorn prismis_daemon.api:app` on 127.0.0.1:8977, serving a sqlite3 .backup copy of the live
database (XDG_DATA_HOME). It used a temp XDG_CONFIG_HOME: the daemon's DEFAULT_CONFIG_TOML with a
throwaway local key, [remote] pointing at that port, and [agent] command set to a script that writes
its argv to a file. The CLI ran with `--remote http://127.0.0.1:8977` and COLUMNS=160.

- **C2** (walk-c2-list.txt): `list --limit 100 --priority high`. Row 23422f90 is "GPT-6.3 Astra ×5"
  with the Sources cell "5 sources: Hacker News, r/OpenAI +3". Every other row has no × and an empty
  Sources cell.
- **C4** (walk-c4-get.txt): `get 23422f90-…`. It shows the Sources row "5 sources: Hacker News,
  r/OpenAI +3", the line "composite · written from 19 articles, 5 sources", the hint "List its sources
  with: prismis-cli members 23422f90-…", and the composite as the Summary.
- **C6** (walk-c6-members.txt, walk-c6-members-vs-endpoint.txt): `members 23422f90-…` prints 19 rows,
  the lead marked and first, each with its source, fetched date, title and full id, then "Open one
  with: prismis-cli get <id>". The comparison with GET /api/entries/23422f90-…/members on the same
  served copy reads: endpoint 19, printed 19, same ids in the same order: True; lead first: True.
- **C7** (walk-c7-open.txt, walk-c7-prompt.txt): `open 23422f90-…` ran the recorder, and the CLI
  printed "claude session ended" with exit 0. The recorded prompt's <article> block carries the
  composite as Summary and a "Sources:" list of 19 lines, one per member, each with its source, title
  and URL. Its "For more, run:" block includes `prismis-cli --remote http://127.0.0.1:8977 members
  23422f90-…`, so the CLI carries the --remote url into the command.

The redaction check rewrote the one member title holding a word on the operator's host list.
