"""Unit tests for the embedding link's observability record, and for the pieces an
article's search vectors are cut into.

Invariants protected:
  - A successful embedding emits embedding.generate with a success status, the model
    name, the real vector dimension and a duration
  - A failure emits a distinguishable error event and still re-raises, so callers keep
    the behavior they have today
  - A piece never tokenizes past the model's max_seq_length, the pieces together hold
    every word of the text in order, and each piece's vector is the vector
    generate_embedding gives that piece alone (piece-search C4, C5)

Success criteria covered:
  SC-5 (the dark links emit records)

Real collaborators throughout: the real sentence-transformers model for the success
path (huggingface_hub resolves its cache at import, before the env seal, so this uses
the machine/CI cache and makes no network call), and a real invalid local model path
for the failure path, which raises before any lookup is attempted.
"""

import uuid

import pytest

from prismis_daemon.embeddings import Embedder
from prismis_daemon.observability import get_logger, set_run_id
from prismis_daemon.verify_chain import read_run_events


def _events_for(run_id: str) -> list[dict]:
    """This run's events only.

    The JSONL is shared by every test in the process, so selection is by a run id
    generated here — a value that cannot appear in any line written before this test.
    """
    return read_run_events(get_logger().base_dir, run_id)


def test_successful_embedding_emits_success_event() -> None:
    """
    SC-5: a generated embedding leaves a record carrying outcome, model and dimension.
    BREAKS: the embed link is dark — the chain (and the unattended daemon) cannot tell
    an embedding that ran from one that never happened.
    """
    run_id = str(uuid.uuid4())
    set_run_id(run_id)

    vector = Embedder().generate_embedding("a short piece of text", title="A title")

    events = [e for e in _events_for(run_id) if e["event"] == "embedding.generate"]
    assert len(events) == 1, f"expected exactly one embedding event, got {events}"
    event = events[0]
    assert event["status"] == "success"
    assert event["model"] == "all-MiniLM-L6-v2"
    assert event["dimension"] == len(vector)
    assert isinstance(event["duration_ms"], int)


def test_failed_embedding_emits_error_event_and_re_raises() -> None:
    """
    SC-5: a failure is a distinguishable event, not silence — and the exception still
    reaches the caller, because every orchestrator call site relies on catching it.

    The model name is a path that cannot resolve locally, so sentence-transformers
    raises for real without any lookup.

    BREAKS: an embedding failure is indistinguishable from an embedding that never ran,
    or the re-raise is dropped and the orchestrator silently believes it succeeded.
    """
    run_id = str(uuid.uuid4())
    set_run_id(run_id)

    with pytest.raises(FileNotFoundError):
        Embedder(model_name="not/a/real/model").generate_embedding("text")

    events = [e for e in _events_for(run_id) if e["event"] == "embedding.generate"]
    assert len(events) == 1
    event = events[0]
    assert event["status"] == "error"
    assert event["model"] == "not/a/real/model"
    assert "not/a/real/model" in event["error"]
    assert isinstance(event["duration_ms"], int)


# ---------------------------------------------------------------------------
# Pieces (piece-search C4, C5): an article's text is cut on the model's own tokens
# into pieces the model reads whole, each with one vector. The real model throughout.
# ---------------------------------------------------------------------------

_SENTENCES = (
    "The harbour town woke slowly under a pale winter sky.",
    "Fishermen hauled their nets across the wet stones, arguing about the weather.",
    "A baker on the corner pulled loaves from an oven older than anyone could remember.",
    "Children ran between the stalls, chasing gulls that never quite let them close.",
    "By noon the market had filled with traders selling wool, cheese and copper pans.",
    "An old ferry captain told anyone who would listen about the storm of his youth.",
    "Rain arrived in the afternoon, soft at first and then hard against the shutters.",
    "The library stayed open late, its reading room warm and smelling of paper.",
    "Someone played an accordion outside the inn, badly but with real conviction.",
    "When evening came the lamps along the quay flickered on one by one.",
)


def _prose(words: int) -> str:
    """Ordinary prose of exactly `words` words, its sentences in a fixed cycle."""
    cycle = " ".join(_SENTENCES).split()
    return " ".join(cycle[i % len(cycle)] for i in range(words))


def test_cut_pieces_fit_the_model_and_keep_every_word_in_order() -> None:
    """
    C4: a 900-word text cuts into at least four pieces, each of which the model's own
    tokenizer encodes, special tokens included, to at most max_seq_length tokens, and
    whose words joined in order are the text's words.
    BREAKS: a piece longer than max_seq_length is silently truncated by the model, so
    its tail is never searchable; a cut that drops or splits words makes text past it
    unmatchable by the query that names it.
    """
    embedder = Embedder()
    text = _prose(900)

    pieces = embedder.cut_pieces(text)

    assert len(pieces) >= 4
    limit = embedder.model.max_seq_length
    assert limit is not None
    for piece in pieces:
        assert len(embedder.model.tokenizer(piece)["input_ids"]) <= limit
    assert [w for piece in pieces for w in piece.split()] == text.split()


def test_embed_pieces_gives_each_piece_its_own_untitled_vector() -> None:
    """
    C5: embed_pieces returns one 384-float vector per piece cut_pieces makes, each equal
    (to float tolerance, since a batch is padded) to generate_embedding of that piece
    with no title.
    BREAKS: a vector built from the title-prefixed text, or a batch whose vectors are
    out of order, matches a query to the wrong part of the article.
    """
    embedder = Embedder()
    text = _prose(900)
    pieces = embedder.cut_pieces(text)

    vectors = embedder.embed_pieces(text)

    assert len(vectors) == len(pieces)
    for piece, vector in zip(pieces, vectors, strict=True):
        assert len(vector) == 384
        assert vector == pytest.approx(embedder.generate_embedding(piece), abs=1e-5)
