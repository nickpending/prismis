"""Embedding generation for semantic search."""

import time
from typing import List

from sentence_transformers import SentenceTransformer

from .observability import log as obs_log


class Embedder:
    """Generate embeddings for semantic search using sentence-transformers.

    Uses all-MiniLM-L6-v2 model (384 dimensions) for local, offline embeddings.
    Model is cached after first load (~25MB).
    """

    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        """Initialize embedder with specified model.

        Args:
            model_name: HuggingFace model name. Default: all-MiniLM-L6-v2
                       (384 dimensions, fast, good semantic matching)
        """
        self.model_name = model_name
        self._model: SentenceTransformer | None = None

    @property
    def model(self) -> SentenceTransformer:
        """Lazy-load model on first use."""
        if self._model is None:
            self._model = SentenceTransformer(self.model_name)
        return self._model

    def generate_embedding(self, text: str, title: str = "") -> List[float]:
        """Generate embedding vector for text.

        Args:
            text: Content text to embed (article content, summary, etc.)
            title: Optional title to prepend for better context

        Returns:
            List of floats (384 dimensions for all-MiniLM-L6-v2)
        """
        start_time = time.time()

        try:
            # Combine title and text for better semantic representation
            if title:
                combined = f"{title}. {text}"
            else:
                combined = text

            # Truncate if too long (model has token limits)
            if len(combined) > 5000:
                combined = combined[:5000]

            # Generate embedding
            embedding = self.model.encode(combined, convert_to_numpy=True)

            # Convert to list for JSON serialization
            vector = embedding.tolist()
        except Exception as e:
            obs_log(
                "embedding.generate",
                model=self.model_name,
                duration_ms=int((time.time() - start_time) * 1000),
                status="error",
                error=str(e),
            )
            # Re-raised so callers keep the behavior they already have: every caller in
            # the orchestrator wraps this in its own try/except that logs and continues.
            raise

        obs_log(
            "embedding.generate",
            model=self.model_name,
            dimension=len(vector),
            duration_ms=int((time.time() - start_time) * 1000),
            status="success",
        )
        return vector

    def cut_pieces(self, text: str) -> list[str]:
        """Cut `text` into pieces the model reads whole, in order, without overlap.

        The text is tokenized with the model's own tokenizer (offsets, no special
        tokens) and cut into windows of max_seq_length minus the 2 special tokens the
        model adds. Each cut falls before the last token inside its window that starts
        a word, so a piece re-tokenizes to the tokens it was cut from; a single word
        longer than a window is cut at the window. Pieces are sliced from `text` by
        offset and stripped, so together they hold every word of `text` in order.
        Window and cut follow docs/work/piece-search/evidence/piece-tokens.txt and
        token-pieces.txt, where word-count cuts and mid-word cuts left pieces the model
        truncated.
        """
        max_seq_length = self.model.max_seq_length
        if max_seq_length is None:
            raise RuntimeError(
                f"Model {self.model_name} did not report a max_seq_length"
            )
        window = max_seq_length - 2
        offsets = self.model.tokenizer(
            text,
            add_special_tokens=False,
            return_offsets_mapping=True,
            verbose=False,
        )["offset_mapping"]
        starts: list[int] = [0]
        first = 0
        while len(offsets) - first > window:
            cut = first + window
            # The last token inside the window that starts a word: whitespace before it.
            for candidate in range(first + window, first, -1):
                start = offsets[candidate][0]
                if start > 0 and text[start - 1].isspace():
                    cut = candidate
                    break
            starts.append(offsets[cut][0])
            first = cut
        bounds = [*starts, len(text)]
        pieces = [text[a:b].strip() for a, b in zip(bounds, bounds[1:], strict=False)]
        return [piece for piece in pieces if piece]

    def embed_pieces(self, text: str) -> list[list[float]]:
        """One vector per piece `cut_pieces` cuts from `text`, in order, encoded in one
        batch with no title prefix: a piece is matched on its own words.

        Raises ValueError when `text` gives no piece, so a blank row is reported as a
        failure rather than stored as pieced with nothing to search, and whatever the
        model raises; each after logging an `embedding.pieces` error event. Callers
        store the row without pieces and log it.
        """
        start_time = time.time()
        try:
            pieces = self.cut_pieces(text)
            if not pieces:
                raise ValueError("the text gives no piece to embed")
            vectors = self.model.encode(pieces, convert_to_numpy=True).tolist()
        except Exception as e:
            obs_log(
                "embedding.pieces",
                model=self.model_name,
                duration_ms=int((time.time() - start_time) * 1000),
                status="error",
                error=str(e),
            )
            raise
        obs_log(
            "embedding.pieces",
            model=self.model_name,
            pieces=len(vectors),
            duration_ms=int((time.time() - start_time) * 1000),
            status="success",
        )
        return vectors

    def get_dimension(self) -> int:
        """Get embedding dimension for this model.

        Returns:
            Embedding dimension (384 for all-MiniLM-L6-v2)
        """
        dimension = self.model.get_embedding_dimension()
        if dimension is None:
            raise RuntimeError(
                f"Model {self.model} did not report an embedding dimension"
            )
        return dimension
