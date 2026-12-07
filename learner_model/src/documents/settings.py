"""Runtime settings for document files, SQLite, and chunking."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


LEARNER_MODEL_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_ROOT = LEARNER_MODEL_ROOT / "data" / "runtime"


def _positive_integer(name: str, default: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = int(raw_value)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive integer.") from error
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _boolean(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    normalized = raw_value.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value.")


@dataclass(frozen=True)
class DocumentSettings:
    database_path: Path
    upload_directory: Path
    max_upload_bytes: int = 20 * 1024 * 1024
    max_pages: int = 300
    max_extracted_characters: int = 5_000_000
    chunk_size: int = 1200
    chunk_overlap: int = 150
    semantic_enabled: bool = True
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str = "main"
    embedding_batch_size: int = 32
    semantic_min_similarity: float = 0.25

    @classmethod
    def from_environment(cls) -> "DocumentSettings":
        settings = cls(
            database_path=Path(
                os.getenv("LEARNER_DOCUMENTS_DB_PATH", str(RUNTIME_ROOT / "learner_documents.sqlite3"))
            ).expanduser(),
            upload_directory=Path(
                os.getenv(
                    "LEARNER_DOCUMENT_UPLOAD_DIR",
                    str(RUNTIME_ROOT / "documents" / "uploads"),
                )
            ).expanduser(),
            max_upload_bytes=_positive_integer("LEARNER_DOCUMENT_MAX_UPLOAD_BYTES", 20 * 1024 * 1024),
            max_pages=_positive_integer("LEARNER_DOCUMENT_MAX_PAGES", 300),
            chunk_size=_positive_integer("LEARNER_DOCUMENT_CHUNK_SIZE", 1200),
            chunk_overlap=_positive_integer("LEARNER_DOCUMENT_CHUNK_OVERLAP", 150),
            semantic_enabled=_boolean("LEARNER_DOCUMENTS_SEMANTIC_ENABLED", True),
            embedding_model=os.getenv(
                "LEARNER_DOCUMENTS_EMBEDDING_MODEL",
                "sentence-transformers/all-MiniLM-L6-v2",
            ).strip(),
            embedding_revision=os.getenv("LEARNER_DOCUMENTS_EMBEDDING_REVISION", "main").strip(),
            embedding_batch_size=_positive_integer("LEARNER_DOCUMENTS_EMBEDDING_BATCH_SIZE", 32),
            semantic_min_similarity=float(os.getenv("LEARNER_DOCUMENTS_SEMANTIC_MIN_SIMILARITY", "0.25")),
        )
        if settings.chunk_overlap >= settings.chunk_size:
            raise ValueError("LEARNER_DOCUMENT_CHUNK_OVERLAP must be smaller than chunk size.")
        if not settings.embedding_model or not settings.embedding_revision:
            raise ValueError("Document embedding model and revision must not be empty.")
        if not -1.0 <= settings.semantic_min_similarity <= 1.0:
            raise ValueError("LEARNER_DOCUMENTS_SEMANTIC_MIN_SIMILARITY must be between -1 and 1.")
        return settings
