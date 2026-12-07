"""SQLite persistence for PDF metadata, original files, and extracted chunks."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Iterator

import numpy as np

from src.documents.schemas import DocumentMetadata
from src.documents.settings import RUNTIME_ROOT


DOCUMENT_DATABASE_ENV = "LEARNER_DOCUMENTS_DB_PATH"
DEFAULT_DATABASE_PATH = RUNTIME_ROOT / "learner_documents.sqlite3"


class DocumentRepository:
    """Store documents, FTS5 chunks, and versioned local embeddings."""

    SCHEMA_VERSION = 1

    def __init__(self, database_path: str | Path | None = None) -> None:
        configured_path = database_path or os.getenv(DOCUMENT_DATABASE_ENV)
        self.database_path = Path(configured_path).expanduser() if configured_path else DEFAULT_DATABASE_PATH

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS documents (
                        document_id TEXT PRIMARY KEY,
                        filename TEXT NOT NULL,
                        uploaded_at TEXT NOT NULL,
                        page_count INTEGER NOT NULL CHECK(page_count > 0),
                        chunk_count INTEGER NOT NULL CHECK(chunk_count > 0),
                        extracted_character_count INTEGER NOT NULL CHECK(extracted_character_count > 0),
                        storage_key TEXT NOT NULL UNIQUE
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS document_chunks (
                        chunk_id TEXT PRIMARY KEY,
                        document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
                        chunk_order INTEGER NOT NULL CHECK(chunk_order > 0),
                        page_number INTEGER NOT NULL CHECK(page_number > 0),
                        text TEXT NOT NULL,
                        UNIQUE(document_id, chunk_order)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_document_chunks_document_page_order "
                    "ON document_chunks(document_id, page_number, chunk_order)"
                )
                connection.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks_fts
                    USING fts5(chunk_id UNINDEXED, document_id UNINDEXED, text, tokenize='unicode61')
                    """
                )
                schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                if schema_version > self.SCHEMA_VERSION:
                    raise RuntimeError(
                        f"Document database schema {schema_version} is newer than this service supports."
                    )
                if schema_version < 1:
                    connection.execute(
                        """
                        CREATE TABLE IF NOT EXISTS document_chunk_embeddings (
                            chunk_id TEXT NOT NULL REFERENCES document_chunks(chunk_id) ON DELETE CASCADE,
                            model_name TEXT NOT NULL,
                            model_revision TEXT NOT NULL,
                            dimensions INTEGER NOT NULL CHECK(dimensions = 384),
                            embedding BLOB NOT NULL CHECK(length(embedding) = 1536),
                            PRIMARY KEY(chunk_id, model_name, model_revision)
                        )
                        """
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_document_embeddings_model "
                        "ON document_chunk_embeddings(model_name, model_revision, chunk_id)"
                    )
                    connection.execute("PRAGMA user_version = 1")
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create database tables and indexes if they are missing."""
        with self._connection():
            pass

    def add_document(
        self,
        metadata: DocumentMetadata,
        *,
        storage_key: str,
        chunks: list[dict[str, str | int]],
        embeddings: np.ndarray | None = None,
        embedding_model: str | None = None,
        embedding_revision: str | None = None,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO documents (
                    document_id, filename, uploaded_at, page_count, chunk_count,
                    extracted_character_count, storage_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    metadata.document_id,
                    metadata.filename,
                    metadata.uploaded_at.isoformat(),
                    metadata.page_count,
                    metadata.chunk_count,
                    metadata.extracted_character_count,
                    storage_key,
                ),
            )
            self._insert_chunks(
                connection,
                metadata.document_id,
                chunks,
                embeddings=embeddings,
                embedding_model=embedding_model,
                embedding_revision=embedding_revision,
            )

    @staticmethod
    def _insert_chunks(
        connection: sqlite3.Connection,
        document_id: str,
        chunks: list[dict[str, str | int]],
        *,
        embeddings: np.ndarray | None,
        embedding_model: str | None,
        embedding_revision: str | None,
    ) -> None:
        connection.executemany(
            """
            INSERT INTO document_chunks (chunk_id, document_id, chunk_order, page_number, text)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    str(chunk["chunk_id"]),
                    document_id,
                    int(chunk["chunk_order"]),
                    int(chunk["page_number"]),
                    str(chunk["text"]),
                )
                for chunk in chunks
            ],
        )
        connection.executemany(
            "INSERT INTO document_chunks_fts (chunk_id, document_id, text) VALUES (?, ?, ?)",
            [(str(chunk["chunk_id"]), document_id, str(chunk["text"])) for chunk in chunks],
        )
        if embeddings is None:
            return
        vectors = np.asarray(embeddings, dtype="<f4")
        if vectors.shape != (len(chunks), 384) or not np.isfinite(vectors).all():
            raise ValueError("Document embeddings must be finite 384-dimensional vectors, one per chunk.")
        if not embedding_model or not embedding_revision:
            raise ValueError("Embedding model and revision are required when storing vectors.")
        connection.executemany(
            """
            INSERT INTO document_chunk_embeddings (
                chunk_id, model_name, model_revision, dimensions, embedding
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    str(chunk["chunk_id"]),
                    embedding_model,
                    embedding_revision,
                    int(vectors.shape[1]),
                    vectors[index].tobytes(),
                )
                for index, chunk in enumerate(chunks)
            ],
        )

    def replace_document_index(
        self,
        metadata: DocumentMetadata,
        *,
        storage_key: str,
        chunks: list[dict[str, str | int]],
        embeddings: np.ndarray | None = None,
        embedding_model: str | None = None,
        embedding_revision: str | None = None,
    ) -> None:
        """Atomically replace one document's chunks and derived indexes."""
        with self._connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM documents WHERE document_id = ?", (metadata.document_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(metadata.document_id)
            connection.execute(
                "DELETE FROM document_chunks_fts WHERE document_id = ?", (metadata.document_id,)
            )
            connection.execute("DELETE FROM document_chunks WHERE document_id = ?", (metadata.document_id,))
            connection.execute(
                """
                UPDATE documents
                SET filename = ?, uploaded_at = ?, page_count = ?, chunk_count = ?,
                    extracted_character_count = ?, storage_key = ?
                WHERE document_id = ?
                """,
                (
                    metadata.filename,
                    metadata.uploaded_at.isoformat(),
                    metadata.page_count,
                    metadata.chunk_count,
                    metadata.extracted_character_count,
                    storage_key,
                    metadata.document_id,
                ),
            )
            self._insert_chunks(
                connection,
                metadata.document_id,
                chunks,
                embeddings=embeddings,
                embedding_model=embedding_model,
                embedding_revision=embedding_revision,
            )

    def get_document(self, document_id: str) -> DocumentMetadata | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT document_id, filename, uploaded_at, page_count, chunk_count,
                       extracted_character_count
                FROM documents WHERE document_id = ?
                """,
                (document_id,),
            ).fetchone()
        return DocumentMetadata.model_validate(dict(row)) if row else None

    def get_storage_key(self, document_id: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT storage_key FROM documents WHERE document_id = ?", (document_id,)
            ).fetchone()
        return str(row["storage_key"]) if row else None

    def list_documents(self) -> list[DocumentMetadata]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT document_id, filename, uploaded_at, page_count, chunk_count,
                       extracted_character_count
                FROM documents ORDER BY uploaded_at DESC, document_id ASC
                """
            ).fetchall()
        return [DocumentMetadata.model_validate(dict(row)) for row in rows]

    def search_candidates(
        self,
        *,
        fts_query: str,
        document_id: str | None,
        limit: int,
    ) -> list[dict[str, object]]:
        filters = ["document_chunks_fts MATCH ?"]
        parameters: list[str | int] = [fts_query]
        if document_id is not None:
            filters.append("c.document_id = ?")
            parameters.append(document_id)
        parameters.append(limit)
        sql = f"""
            SELECT c.document_id, d.filename AS document_name, c.page_number,
                   c.chunk_id, c.chunk_order, c.text, bm25(document_chunks_fts) AS bm25_score
            FROM document_chunks_fts
            JOIN document_chunks AS c ON c.chunk_id = document_chunks_fts.chunk_id
            JOIN documents AS d ON d.document_id = c.document_id
            WHERE {' AND '.join(filters)}
            ORDER BY bm25(document_chunks_fts) ASC
            LIMIT ?
        """
        with self._connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]

    def search_semantic_candidates(
        self,
        *,
        embedding: np.ndarray,
        model_name: str,
        model_revision: str,
        document_id: str | None,
        limit: int,
    ) -> list[dict[str, object]]:
        """Rank filtered stored vectors by cosine similarity using NumPy."""
        query_vector = np.asarray(embedding, dtype=np.float32).reshape(-1)
        if query_vector.shape != (384,) or not np.isfinite(query_vector).all():
            raise ValueError("Query embedding must be a finite 384-dimensional vector.")
        query_norm = float(np.linalg.norm(query_vector))
        if query_norm == 0.0:
            return []
        query_vector = query_vector / query_norm

        sql = """
            SELECT c.document_id, d.filename AS document_name, c.page_number,
                   c.chunk_id, c.chunk_order, c.text, e.dimensions, e.embedding
            FROM document_chunk_embeddings AS e
            JOIN document_chunks AS c ON c.chunk_id = e.chunk_id
            JOIN documents AS d ON d.document_id = c.document_id
            WHERE e.model_name = ? AND e.model_revision = ?
        """
        parameters: list[str | int] = [model_name, model_revision]
        if document_id is not None:
            sql += " AND c.document_id = ?"
            parameters.append(document_id)
        with self._connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()

        ranked: list[dict[str, object]] = []
        for row in rows:
            if int(row["dimensions"]) != 384:
                continue
            vector = np.frombuffer(row["embedding"], dtype="<f4")
            if vector.shape != (384,) or not np.isfinite(vector).all():
                continue
            norm = float(np.linalg.norm(vector))
            if norm == 0.0:
                continue
            similarity = float(np.dot(query_vector, vector / norm))
            candidate = dict(row)
            candidate.pop("embedding", None)
            candidate["similarity_score"] = max(-1.0, min(1.0, similarity))
            ranked.append(candidate)
        ranked.sort(key=lambda candidate: (-float(candidate["similarity_score"]), int(candidate["chunk_order"])))
        return ranked[:limit]

    def count_embeddings(
        self,
        *,
        document_id: str | None = None,
        model_name: str | None = None,
        model_revision: str | None = None,
    ) -> int:
        filters: list[str] = []
        parameters: list[str] = []
        if document_id is not None:
            filters.append("c.document_id = ?")
            parameters.append(document_id)
        if model_name is not None:
            filters.append("e.model_name = ?")
            parameters.append(model_name)
        if model_revision is not None:
            filters.append("e.model_revision = ?")
            parameters.append(model_revision)
        sql = """
            SELECT COUNT(*) FROM document_chunk_embeddings AS e
            JOIN document_chunks AS c ON c.chunk_id = e.chunk_id
        """
        if filters:
            sql += " WHERE " + " AND ".join(filters)
        with self._connection() as connection:
            return int(connection.execute(sql, parameters).fetchone()[0])
