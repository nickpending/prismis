"""GET /api/search's `author` filter narrows the KNN candidates and joins the others.

Invariant protected:
  - author constrains the KNN candidate query itself, so a matching item outside the
    unfiltered top-100 nearest neighbours is still found
  - author with source, or with kind, returns only items satisfying every filter
  - without author, search returns what it returned before, authorless items
    included, and filters_applied reports the author or null
  - a query whose words sit only past a story's opening finds that story first
    (piece-search C1)

Success criteria covered: C2, C3, C4; piece-search C1.

Real app, real sqlite-vec database, real Embedder for the query text. Rows are seeded
with an analysis.metrics.author directly: these tests are about the filter, and the
fetcher's capture is proven through the real pipeline in
test_author_filter_rss_integration.py.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from prismis_daemon.api import app, get_storage
from prismis_daemon.embeddings import Embedder
from prismis_daemon.models import ContentItem
from prismis_daemon.storage import Storage
from conftest import TEST_API_KEY, add_new_content

QUERY = "local-first databases"

# More than search_content's KNN candidate pool of 100, so every noise item outranks
# the far item and an unfiltered scan never reaches it.
NOISE_COUNT = 105


def _unit_vector(dim: int, size: int = 384) -> list[float]:
    emb = [0.0] * size
    emb[dim] = 1.0
    return emb


def _orthogonal_to(vector: list[float]) -> list[float]:
    """A unit vector at cosine similarity 0 to `vector`: farther from the query than
    any noise item, yet still at relevance >= 0 so min_score=0.0 keeps it."""
    basis = _unit_vector(1, len(vector))
    projection = sum(a * b for a, b in zip(basis, vector, strict=True))
    rest = [a - projection * b for a, b in zip(basis, vector, strict=True)]
    norm = sum(x * x for x in rest) ** 0.5
    return [x / norm for x in rest]


def _client_over(storage: Storage) -> Iterator[TestClient]:
    def override_get_storage() -> Iterator[Storage]:
        yield storage

    app.dependency_overrides[get_storage] = override_get_storage
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def _search(client: TestClient, **params: str) -> dict[str, Any]:
    response = client.get(
        "/api/search",
        params={"q": QUERY, "min_score": 0.0, "limit": 50, **params},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _external_ids(data: dict[str, Any]) -> set[str]:
    return {item["external_id"] for item in data["items"]}


@pytest.fixture
def far_author_client(test_db: Path) -> Iterator[TestClient]:
    """105 items by someone else at the query's own embedding, and Simon's item
    orthogonal to it, so all 105 lie nearer the query than Simon's."""
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/rss", "rss", "Mixed Feed")
    query_embedding = Embedder().generate_embedding(text=QUERY)

    for i in range(NOISE_COUNT):
        content_id = add_new_content(
            storage,
            ContentItem(
                source_id=source_id,
                external_id=f"noise-{i}",
                title=f"Noise item {i}",
                url=f"https://example.com/noise/{i}",
                content="Noise content",
                priority="low",
                analysis={"metrics": {"author": "Someone Else"}},
            ),
        )
        storage.add_embedding(content_id, query_embedding)

    content_id = add_new_content(
        storage,
        ContentItem(
            source_id=source_id,
            external_id="simon",
            title="Simon's far item",
            url="https://example.com/simon",
            content="Far content",
            priority="low",
            analysis={"metrics": {"author": "Simon Willison"}},
        ),
    )
    storage.add_embedding(content_id, _orthogonal_to(query_embedding))

    yield from _client_over(storage)


def test_author_finds_an_item_outside_the_unfiltered_top_100(
    far_author_client: TestClient,
) -> None:
    """
    INVARIANT: author=simon returns Simon's item though 105 others lie nearer the
               query; without author it is absent, proving it lies outside the
               unfiltered top-100 candidates
    BREAKS: matching the author over the top 100 after the KNN's LIMIT returns
            nothing for author=simon
    """
    assert _external_ids(_search(far_author_client, author="simon")) == {"simon"}
    assert "simon" not in _external_ids(_search(far_author_client))


@pytest.fixture
def composed_client(test_db: Path) -> Iterator[TestClient]:
    """Four items sharing one embedding: Jane Doe under Blog A (tutorial) and under
    Blog B (release), Other Person under Blog A, and an authorless Blog A item."""
    storage = Storage(test_db)
    blog_a = storage.add_source("https://a.example.com/rss", "rss", "Blog A")
    blog_b = storage.add_source("https://b.example.com/rss", "rss", "Blog B")
    seeds = [
        ("jane-a", blog_a, "Jane Doe", "tutorial"),
        ("jane-b", blog_b, "Jane Doe", "release"),
        ("other-a", blog_a, "Other Person", "tutorial"),
        ("nobody-a", blog_a, None, "tutorial"),
    ]
    for external_id, source_id, author, kind in seeds:
        analysis: dict[str, Any] = {"kind": kind, "kind_confidence": 0.9}
        if author:
            analysis["metrics"] = {"author": author}
        content_id = add_new_content(
            storage,
            ContentItem(
                source_id=source_id,
                external_id=external_id,
                title=f"Item {external_id}",
                url=f"https://example.com/{external_id}",
                content="Body text",
                priority="high",
                analysis=analysis,
            ),
        )
        storage.add_embedding(content_id, _unit_vector(0))

    yield from _client_over(storage)


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"author": "jane", "source": "blog a"}, {"jane-a"}),
        ({"author": "jane", "kind": "release"}, {"jane-b"}),
        ({"author": "jane"}, {"jane-a", "jane-b"}),
    ],
)
def test_author_joins_source_and_kind(
    composed_client: TestClient, params: dict[str, str], expected: set[str]
) -> None:
    """
    INVARIANT: author with source or kind returns only items satisfying every
               given filter; author alone returns every item of that author
    BREAKS: an author condition that replaces the source or kind condition returns
            Jane Doe's Blog B item for author=jane&source=blog a
    """
    assert _external_ids(_search(composed_client, **params)) == expected


def test_no_author_keeps_authorless_items_and_reports_null(
    composed_client: TestClient,
) -> None:
    """
    INVARIANT: without author every item returns, the authorless one included, and
               filters_applied.author is null; with author it echoes the value
    BREAKS: an author clause added unconditionally drops the authorless item from
            every plain search; a filters_applied without author hides the filter
    """
    unfiltered = _search(composed_client)
    assert _external_ids(unfiltered) == {"jane-a", "jane-b", "other-a", "nobody-a"}
    assert "author" in unfiltered["filters_applied"]
    assert unfiltered["filters_applied"]["author"] is None

    filtered = _search(composed_client, author="jane")
    assert filtered["filters_applied"]["author"] == "jane"


# Keyword search (piece-search C1): a story whose only mention of the asked words sits
# far past what its row vector reads is still found first, by its words. The twelve
# escape stories share the query's topic and none of its words, stems included: one
# holding 'leak' would match 'leaked' and, nearest by row vector, win the tie on best
# rank by reciprocal-rank fusion.

_GPU_ESCAPES = (
    "Researchers showed a crafted container image escaping to the GPU host by abusing "
    "the NVIDIA container toolkit's library mounts.",
    "A symlink race in the GPU device plugin let a pod write outside its root "
    "filesystem and take over the node.",
    "The container runtime hook that injects GPU drivers trusted a path the image "
    "controlled, so a malicious image ran code as root on the host.",
    "Kubernetes clusters sharing accelerators were exposed when a CUDA container "
    "mounted the host's driver directory read-write.",
    "A proof of concept escapes a GPU-enabled container through the ldconfig call the "
    "toolkit runs before the workload starts.",
    "Cloud GPU instances running untrusted notebooks were found to pass host file "
    "descriptors into the container namespace.",
    "The patch for the GPU operator closes a privilege escalation in which a "
    "container could load a kernel module through the driver installer.",
    "An attacker with access to a shared inference cluster broke out of the container "
    "by replacing a library the GPU hook copies in.",
    "Security teams are auditing AI training clusters after a container escape in "
    "the accelerator runtime was disclosed.",
    "The fix moves GPU device setup out of the container's mount namespace, which "
    "had let an image redirect writes to the host.",
    "A misconfigured privileged GPU daemonset gave every training job a path to the "
    "host's process table and its credentials.",
    "Vendors shipped updates for the GPU container stack after researchers chained "
    "two bugs into a full host compromise.",
)

_BILLING = (
    "Cloud invoices grew again this quarter as teams left reserved capacity unused. ",
    "The finance group mapped every line item to a cost centre before the audit. ",
    "Committed use discounts only pay off when workloads stay steady all year. ",
    "Egress charges surprised the analytics team after the new dashboard shipped. ",
    "Tagging policies decide which department pays for a shared database cluster. ",
    "Spot capacity cut the batch bill in half, at the price of retries. ",
    "The billing export lands in a warehouse table that finance queries each morning. ",
    "Budgets and alerts fire when a project's spend crosses its monthly forecast. ",
)


@pytest.fixture
def late_words_client(test_db: Path) -> Iterator[TestClient]:
    """Twelve stories about GPU container escapes and one target story about cloud
    billing whose only mention of the query comes after 2,000 words on billing, each
    with the row vector the real Embedder gives it as the pipeline would."""
    storage = Storage(test_db)
    source_id = storage.add_source("https://example.com/rss", "rss", "Feed")
    embedder = Embedder()

    def store(external_id: str, title: str, content: str) -> None:
        content_id = add_new_content(
            storage,
            ContentItem(
                source_id=source_id,
                external_id=external_id,
                title=title,
                url=f"https://example.com/{external_id}",
                content=content,
            ),
        )
        storage.add_embedding(
            content_id, embedder.generate_embedding(text=content, title=title)
        )

    for n, opening in enumerate(_GPU_ESCAPES):
        store(f"gpu-{n}", f"GPU container escape, part {n + 1}", opening)
    words: list[str] = []
    while len(words) < 2000:
        words.extend(_BILLING[len(words) % len(_BILLING)].split())
    store(
        "target",
        "What our cloud bill taught us",
        " ".join(words[:2000])
        + " In a footnote, the dcgm exporter leaked tenant snapshots.",
    )

    yield from _client_over(storage)


def test_a_late_words_query_finds_its_story_first(
    late_words_client: TestClient,
) -> None:
    """
    piece-search C1: GET /api/search for 'dcgm exporter leaked tenant snapshots' with
    min_score 0 returns the cloud-billing story whose only mention of those words
    follows 2,000 words on billing first, ahead of twelve GPU container-escape stories.
    BREAKS: search reads only what a vector of the opening holds, so a story found by
    words past it ranks below every story that sounds like the query. Before keyword
    search (row vectors alone, and with the dropped search pieces) this fixture put the
    target 12th of 13.
    """
    data = _search(late_words_client, q="dcgm exporter leaked tenant snapshots")

    ranked = [item["external_id"] for item in data["items"]]
    assert ranked[0] == "target", ranked
