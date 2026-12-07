"""HTTP routes for PDF ingestion, listing, and knowledge retrieval."""

from __future__ import annotations

import sqlite3
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status

from src.documents.ingestion import DocumentIngestionError
from src.documents.schemas import (
    DocumentMetadata,
    DocumentRetrieveRequest,
    DocumentRetrievalResponse,
    DocumentSearchRequest,
)
from src.documents.service import DocumentNotFoundError, DocumentService


router = APIRouter(prefix="/documents", tags=["PDF documents"])


@lru_cache(maxsize=1)
def get_document_service() -> DocumentService:
    return DocumentService()


@router.post("/upload", response_model=DocumentMetadata, status_code=status.HTTP_201_CREATED)
async def upload_document(
    service: Annotated[DocumentService, Depends(get_document_service)],
    file: UploadFile = File(..., description="Educational PDF file"),
) -> DocumentMetadata:
    try:
        file_bytes = await file.read(service.settings.max_upload_bytes + 1)
        return service.upload(filename=file.filename, file_bytes=file_bytes)
    except DocumentIngestionError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not store the uploaded document.",
        ) from error
    finally:
        await file.close()


@router.get("", response_model=list[DocumentMetadata])
def list_documents(
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> list[DocumentMetadata]:
    try:
        return service.list_documents()
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not list stored documents.") from error


@router.get("/{document_id}", response_model=DocumentMetadata)
def get_document(
    document_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> DocumentMetadata:
    try:
        return service.get_document(document_id)
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail="Document not found.") from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not retrieve document metadata.") from error


@router.post("/{document_id}/reindex", response_model=DocumentMetadata)
def reindex_document(
    document_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> DocumentMetadata:
    """Rebuild the page-local chunk and retrieval indexes from the saved PDF."""
    try:
        return service.reindex(document_id)
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail="Document not found.") from error
    except DocumentIngestionError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not re-index the stored PDF.") from error


def _retrieve(
    *,
    service: DocumentService,
    question: str,
    top_k: int,
    document_id: str | None,
) -> DocumentRetrievalResponse:
    try:
        return service.retrieve(question=question, top_k=top_k, document_id=document_id)
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail="Document not found.") from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not search stored document text.") from error


@router.post("/retrieve", response_model=DocumentRetrievalResponse)
def retrieve_documents(
    request: DocumentSearchRequest,
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> DocumentRetrievalResponse:
    """Search all stored PDFs, optionally limiting the search to one document."""
    return _retrieve(
        service=service,
        question=request.question,
        top_k=request.top_k,
        document_id=request.document_id,
    )


@router.post("/{document_id}/retrieve", response_model=DocumentRetrievalResponse)
def retrieve_document(
    document_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    request: DocumentRetrieveRequest,
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> DocumentRetrievalResponse:
    return _retrieve(
        service=service,
        question=request.question,
        top_k=request.top_k,
        document_id=document_id,
    )
