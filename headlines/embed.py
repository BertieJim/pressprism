"""Local text embeddings (fastembed, bge-small) — the zero-token workhorse
for event clustering. The LLM is only consulted where vectors are unsure.
"""

import os

import numpy as np

_model = None
DIM = 384


def _get_model():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        # FASTEMBED_CACHE lets the model live on a persistent volume in prod
        # so it isn't re-downloaded on every container rebuild.
        _model = TextEmbedding("BAAI/bge-small-en-v1.5",
                               cache_dir=os.environ.get("FASTEMBED_CACHE") or None)
    return _model


def embed_texts(texts: list) -> np.ndarray:
    """Return L2-normalized float32 embeddings, shape (len(texts), DIM)."""
    vectors = np.array(list(_get_model().embed(texts)), dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-9)


def to_blob(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def running_mean(centroid: np.ndarray, n: int, new_vec: np.ndarray) -> np.ndarray:
    updated = (centroid * n + new_vec) / (n + 1)
    return updated / max(np.linalg.norm(updated), 1e-9)
