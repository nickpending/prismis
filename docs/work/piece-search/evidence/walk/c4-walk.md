# piece-search C4 walk: migration 10 on production copies

Run on <host>, 2026-12-12, with the installed code at main 75fc118 (`git archive 75fc118 daemon` in its own venv).

<host>'s production database is at user_version 6, because the last deploy predates migrations 7 to 10. The walk was therefore run on two fresh `.backup` copies:

- **v9 copy**, the walk's own case. The pre-revision main f5593b4 (9 migrations, piece tables) brought this copy to user_version 9 first. Then the installed init_db ran migration 10.
- **v6 copy**, the deploy path. The installed init_db ran migrations 7 to 10 on it, as the deploy will.

Each run uses `c4.py` (saved beside this file). It records user_version, row counts and file size before and after. It times `init_db`, which includes init_db's own VACUUM INTO backup. It counts search_text rows against content, and runs the FTS5 integrity-check.

Result: **passed** on both copies.

- Every content row has exactly one search_text row, and no search_text row lacks its content row.
- The piece tables are gone.
- idx_content_search and the three triggers exist.
- The integrity-check raised nothing.
- init_db took 34.5 s on the v9 copy and 40.8 s on the v6 copy.
- The file grew from 1.01 GB to 1.45 GB.

```
== v9 copy ==
before: user_version=9 content_rows=45986 size_bytes=1010032640 piece_tables=['content_pieces', 'sqlite_autoindex_content_pieces_1', 'sqlite_autoindex_vec_pieces_info_1', 'sqlite_autoindex_vec_pieces_vector_chunks00_1', 'vec_pieces', 'vec_pieces_chunks', 'vec_pieces_info', 'vec_pieces_rowids', 'vec_pieces_vector_chunks00'] search_text=False
init_db seconds=34.5
after: user_version=10 content_rows=45986 size_bytes=1446055936 piece_tables=[]
search_text rows=45986 content rows without search_text=0 search_text rows without content=0
has search_fts=True has idx_content_search=True triggers=['search_text_ad', 'search_text_ai', 'search_text_au']
FTS5 integrity-check: passed (raised nothing)
== v6 copy (deploy path) ==
before: user_version=6 content_rows=45986 size_bytes=1003810816 piece_tables=[] search_text=False
init_db seconds=40.8
after: user_version=10 content_rows=45986 size_bytes=1446055936 piece_tables=[]
search_text rows=45986 content rows without search_text=0 search_text rows without content=0
has search_fts=True has idx_content_search=True triggers=['search_text_ad', 'search_text_ai', 'search_text_au']
FTS5 integrity-check: passed (raised nothing)
```
