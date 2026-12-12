"""search_content orders by rank, never by the relevance score, which it rounds to 3
decimals only as reported (gh #14, then piece-search).

gh #14 found results sorted on the rounded score, so two items it tied kept candidate
order by accident. Search now orders story leads by their best rank in the row-vector
and keyword lists, so neither the rounded nor the raw score decides the order: the
nearer item comes first even though the farther one's raw score is higher, and both
report the same rounded score.

Geometry (score = sim*0.80 + priority_weight*0.10 + authority*0.10, rss authority 0.6):
  nearer  : cos 0.9624, medium (0.5) -> 0.76992 + 0.05 + 0.06 = 0.87992 -> 0.880
  farther : cos 0.9000, high   (1.0) -> 0.72000 + 0.10 + 0.06 = 0.88000 -> 0.880
"""

import math
from pathlib import Path

from conftest import add_new_content
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage


def _unit_vector_at(cos_theta: float) -> list[float]:
    emb = [0.0] * 384
    emb[0] = cos_theta
    emb[1] = math.sqrt(1 - cos_theta**2)
    return emb


def test_search_orders_by_rank_and_rounds_only_the_reported_score(
    test_db: Path,
) -> None:
    """BREAKS: sorting on a score, raw or rounded, puts the farther item first, so a
    priority boost outranks a nearer match; or the reported score is not rounded."""
    storage = Storage(test_db)
    src_id = storage.add_source("https://example.com/feed", "rss", "RSS Feed")
    nearer = add_new_content(
        storage,
        ContentItem(
            source_id=src_id,
            external_id="nearer-lower-score",
            title="Nearer, lower raw score",
            url="https://example.com/nearer",
            content="content",
            priority="medium",
        ),
    )
    farther = add_new_content(
        storage,
        ContentItem(
            source_id=src_id,
            external_id="farther-higher-score",
            title="Farther, higher raw score",
            url="https://example.com/farther",
            content="content",
            priority="high",
        ),
    )
    storage.add_embedding(nearer, _unit_vector_at(0.9624))
    storage.add_embedding(farther, _unit_vector_at(0.9000))

    results = storage.search_content(_unit_vector_at(1.0), "", limit=10, min_score=0.0)

    assert [r["title"] for r in results] == [
        "Nearer, lower raw score",
        "Farther, higher raw score",
    ]
    assert [r["relevance_score"] for r in results] == [0.88, 0.88]
