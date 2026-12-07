"""Document ingestion and retrieval orchestration."""

from __future__ import annotations

import logging
from uuid import uuid4

import numpy as np

from src.documents.embeddings import EMBEDDING_DIMENSION, SentenceTransformerEmbedder, TextEmbedder
from src.documents.ingestion import DocumentIngestionError, parse_pdf_upload
from src.documents.repository import DocumentRepository
from src.documents.retrieval import HybridRetriever
from src.documents.schemas import (
    DocumentMetadata,
    DocumentRetrievalResponse,
)
from src.documents.settings import DocumentSettings


logger = logging.getLogger(__name__)
_DEFAULT_EMBEDDER = object()


class DocumentNotFoundError(Exception):
    """Raised when an API request names no stored document."""


class DocumentService:
    """Store uploaded PDFs and retrieve source passages from extracted text."""

    def __init__(
        self,
        *,
        settings: DocumentSettings | None = None,
        repository: DocumentRepository | None = None,
        embedder: TextEmbedder | None | object = _DEFAULT_EMBEDDER,
    ) -> None:
        self.settings = settings or DocumentSettings.from_environment()
        self.repository = repository or DocumentRepository(self.settings.database_path)
        if not self.settings.semantic_enabled:
            self.embedder: TextEmbedder | None = None
        elif embedder is _DEFAULT_EMBEDDER:
            self.embedder = SentenceTransformerEmbedder(
                model_name=self.settings.embedding_model,
                model_revision=self.settings.embedding_revision,
                batch_size=self.settings.embedding_batch_size,
            )
        else:
            self.embedder = embedder  # type: ignore[assignment]
        self.retriever = HybridRetriever(
            self.repository,
            embedder=self.embedder,
            model_name=self.settings.embedding_model,
            model_revision=self.settings.embedding_revision,
            min_semantic_similarity=self.settings.semantic_min_similarity,
        )

    def _encode_chunks(self, chunks: list[dict[str, str | int]]) -> np.ndarray | None:
        if self.embedder is None:
            return None
        try:
            texts = [str(chunk["text"]) for chunk in chunks]
            vectors = np.asarray(self.embedder.encode(texts), dtype=np.float32)
            if vectors.shape != (len(chunks), EMBEDDING_DIMENSION) or not np.isfinite(vectors).all():
                raise ValueError("Embedding provider returned invalid vectors.")
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            if np.any(norms == 0.0):
                raise ValueError("Embedding provider returned a zero vector.")
            return vectors / norms
        except Exception:
            logger.warning(
                "Document embeddings are unavailable; storing or searching with SQLite FTS5 only.",
                exc_info=True,
            )
            return None

    def upload(self, *, filename: str | None, file_bytes: bytes) -> DocumentMetadata:
        parsed = parse_pdf_upload(
            filename=filename,
            file_bytes=file_bytes,
            settings=self.settings,
            document_id=uuid4().hex,
        )
        embeddings = self._encode_chunks(parsed.chunks)

        upload_directory = self.settings.upload_directory.resolve()
        upload_directory.mkdir(parents=True, exist_ok=True)
        stored_path = (upload_directory / parsed.storage_key).resolve()
        if stored_path.parent != upload_directory:
            raise DocumentIngestionError("The generated document storage path is invalid.", status_code=500)

        try:
            with stored_path.open("xb") as uploaded_file:
                uploaded_file.write(parsed.file_bytes)
            self.repository.add_document(
                parsed.metadata,
                storage_key=parsed.storage_key,
                chunks=parsed.chunks,
                embeddings=embeddings,
                embedding_model=self.settings.embedding_model if embeddings is not None else None,
                embedding_revision=self.settings.embedding_revision if embeddings is not None else None,
            )
        except Exception:
            stored_path.unlink(missing_ok=True)
            raise
        return parsed.metadata

    def reindex(self, document_id: str) -> DocumentMetadata:
        """Re-extract a saved PDF and atomically replace its derived indexes."""
        current = self.get_document(document_id)
        storage_key = self.repository.get_storage_key(document_id)
        if storage_key is None:
            raise DocumentNotFoundError(document_id)
        upload_directory = self.settings.upload_directory.resolve()
        stored_path = (upload_directory / storage_key).resolve()
        if stored_path.parent != upload_directory or not stored_path.is_file():
            raise DocumentIngestionError(
                "The stored source PDF is missing or has an invalid storage path.",
                status_code=409,
            )
        parsed = parse_pdf_upload(
            filename=current.filename,
            file_bytes=stored_path.read_bytes(),
            settings=self.settings,
            document_id=document_id,
        )
        metadata = parsed.metadata.model_copy(update={"uploaded_at": current.uploaded_at})
        embeddings = self._encode_chunks(parsed.chunks)
        try:
            self.repository.replace_document_index(
                metadata,
                storage_key=storage_key,
                chunks=parsed.chunks,
                embeddings=embeddings,
                embedding_model=self.settings.embedding_model if embeddings is not None else None,
                embedding_revision=self.settings.embedding_revision if embeddings is not None else None,
            )
        except KeyError as error:
            raise DocumentNotFoundError(document_id) from error
        return metadata

    def get_document(self, document_id: str) -> DocumentMetadata:
        document = self.repository.get_document(document_id)
        if document is None:
            raise DocumentNotFoundError(document_id)
        return document

    def list_documents(self) -> list[DocumentMetadata]:
        return self.repository.list_documents()

    def retrieve(
        self,
        *,
        question: str,
        document_id: str | None = None,
        top_k: int = 5,
    ) -> DocumentRetrievalResponse:
        if document_id is not None:
            self.get_document(document_id)
        result = self.retriever.retrieve(
            question=question,
            document_id=document_id,
            top_k=top_k,
        )
        return DocumentRetrievalResponse(
            question=question,
            document_filter=document_id,
            retrieval_method=result.retrieval_method,
            passages=result.passages,
        )
