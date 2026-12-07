"""Validated API contracts for uploaded documents and retrieval."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Annotated


DocumentId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
NonEmptyQuestion = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
]


class DocumentMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: DocumentId
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    uploaded_at: datetime
    page_count: int = Field(ge=1)
    chunk_count: int = Field(ge=1)
    extracted_character_count: int = Field(ge=1)


class DocumentRetrieveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: NonEmptyQuestion
    top_k: int = Field(default=5, ge=1, le=20)


class DocumentSearchRequest(DocumentRetrieveRequest):
    document_id: DocumentId | None = None


class RetrievedDocumentPassage(BaseModel):
    document_id: DocumentId
    document_name: str
    page_number: int = Field(ge=1)
    chunk_id: str
    chunk_order: int = Field(ge=1)
    text: str
    relevance_score: float = Field(ge=0)


class DocumentRetrievalResponse(BaseModel):
    question: str
    document_filter: DocumentId | None
    retrieval_method: str
    passages: list[RetrievedDocumentPassage]
