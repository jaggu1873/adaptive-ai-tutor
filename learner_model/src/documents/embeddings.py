"""Lazy CPU sentence embeddings for local document retrieval."""

from __future__ import annotations

import os
from threading import Lock
from typing import Protocol

import numpy as np


EMBEDDING_DIMENSION = 384


class TextEmbedder(Protocol):
    """Encode text batches into normalized float32 vectors."""

    model_name: str
    model_revision: str

    def encode(self, texts: list[str]) -> np.ndarray: ...


class SentenceTransformerEmbedder:
    """Load MiniLM only on the first encode call and reuse it thereafter.

    Importing this module does not import sentence-transformers or load model
    weights. The Hugging Face Hub cache is used by Sentence Transformers.
    """

    def __init__(
        self,
        *,
        model_name: str,
        model_revision: str,
        batch_size: int = 32,
    ) -> None:
        self.model_name = model_name
        self.model_revision = model_revision
        self.batch_size = batch_size
        self._model = None
        self._load_error: Exception | None = None
        self._load_lock = Lock()

    def _get_model(self):
        if self._model is not None:
            return self._model
        if self._load_error is not None:
            raise RuntimeError("The document embedding model is unavailable.") from self._load_error

        with self._load_lock:
            if self._model is not None:
                return self._model
            if self._load_error is not None:
                raise RuntimeError("The document embedding model is unavailable.") from self._load_error
            try:
                # This classroom is designed for local-only use. Ensure the
                # Hub fails immediately for an uncached model so retrieval can
                # fall back to its indexed SQLite FTS5 search without retries.
                os.environ["HF_HUB_OFFLINE"] = "1"
                os.environ["TRANSFORMERS_OFFLINE"] = "1"
                from sentence_transformers import SentenceTransformer

                model = SentenceTransformer(
                    self.model_name,
                    revision=self.model_revision,
                    device="cpu",
                    local_files_only=True,
                )
                model.eval()
                self._model = model
                return model
            except Exception as error:
                # Cache the failure so a missing model or blocked dependency does
                # not trigger a repeated load attempt on every request.
                self._load_error = error
                raise RuntimeError("The document embedding model is unavailable.") from error

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, EMBEDDING_DIMENSION), dtype=np.float32)
        model = self._get_model()
        vectors = model.encode(
            texts,
            batch_size=self.batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)
