"""PDF validation, page text extraction, and document chunk construction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
import re
import unicodedata
from uuid import uuid4

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from src.documents.chunking import chunk_page_text
from src.documents.schemas import DocumentMetadata
from src.documents.settings import DocumentSettings


class DocumentIngestionError(Exception):
    """An upload error safe to return to the API caller."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ParsedDocument:
    metadata: DocumentMetadata
    storage_key: str
    file_bytes: bytes
    chunks: list[dict[str, str | int]]


def clean_filename(filename: str | None) -> str:
    if not filename:
        raise DocumentIngestionError("A PDF filename is required.", status_code=400)
    basename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    safe_name = "".join(character for character in basename if ord(character) >= 32 and ord(character) != 127)
    safe_name = safe_name.strip()[:255]
    if not safe_name:
        raise DocumentIngestionError("The supplied PDF filename is invalid.", status_code=400)
    return safe_name


def _normalize_extracted_text(text: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = "".join(
        character
        if character in "\n\r\t" or ord(character) >= 32
        else " "
        for character in normalized
    )
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in normalized.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def parse_pdf_upload(
    *,
    filename: str | None,
    file_bytes: bytes,
    settings: DocumentSettings,
    document_id: str | None = None,
) -> ParsedDocument:
    """Validate a PDF and extract page-local chunks, retaining source pages."""
    safe_name = clean_filename(filename)
    if not file_bytes:
        raise DocumentIngestionError("The uploaded file is empty.", status_code=400)
    if len(file_bytes) > settings.max_upload_bytes:
        raise DocumentIngestionError(
            f"PDF exceeds the {settings.max_upload_bytes}-byte upload limit.",
            status_code=413,
        )
    if b"%PDF-" not in file_bytes[:1024]:
        raise DocumentIngestionError("The uploaded file is not a valid PDF.", status_code=400)

    try:
        reader = PdfReader(BytesIO(file_bytes), strict=False)
        if reader.is_encrypted:
            raise DocumentIngestionError(
                "Password-protected PDFs are not supported. Upload an unlocked PDF.",
                status_code=422,
            )
        page_count = len(reader.pages)
    except DocumentIngestionError:
        raise
    except (PdfReadError, OSError, ValueError, EOFError) as error:
        raise DocumentIngestionError("The PDF is unreadable or malformed.", status_code=400) from error

    if page_count < 1:
        raise DocumentIngestionError("The PDF contains no pages.", status_code=422)
    if page_count > settings.max_pages:
        raise DocumentIngestionError(
            f"PDF has {page_count} pages; the limit is {settings.max_pages}.",
            status_code=413,
        )

    text_by_page: list[tuple[int, str]] = []
    extracted_character_count = 0
    try:
        for page_number, page in enumerate(reader.pages, start=1):
            text = _normalize_extracted_text(page.extract_text())
            if text:
                text_by_page.append((page_number, text))
                extracted_character_count += len(text)
                if extracted_character_count > settings.max_extracted_characters:
                    raise DocumentIngestionError(
                        "The PDF contains too much extractable text for this service.",
                        status_code=413,
                    )
    except DocumentIngestionError:
        raise
    except Exception as error:
        raise DocumentIngestionError(
            "Text extraction failed. The PDF may be damaged or use unsupported encoding.",
            status_code=422,
        ) from error

    if not text_by_page or not any(character.isalnum() for _, text in text_by_page for character in text):
        raise DocumentIngestionError(
            "No usable selectable text was extracted. Scanned or image-only PDFs require OCR, which is not enabled.",
            status_code=422,
        )

    generated_id = document_id or uuid4().hex
    chunks: list[dict[str, str | int]] = []
    for page_number, text in text_by_page:
        page_chunks = chunk_page_text(
            text,
            chunk_size=settings.chunk_size,
            overlap=settings.chunk_overlap,
        )
        for page_chunk in page_chunks:
            chunk_order = len(chunks) + 1
            chunks.append(
                {
                    "chunk_id": f"{generated_id}:{chunk_order:06d}",
                    "chunk_order": chunk_order,
                    "page_number": page_number,
                    "text": page_chunk,
                }
            )

    if not chunks:
        raise DocumentIngestionError("No usable text chunks could be created.", status_code=422)

    metadata = DocumentMetadata(
        document_id=generated_id,
        filename=safe_name,
        uploaded_at=datetime.now(timezone.utc),
        page_count=page_count,
        chunk_count=len(chunks),
        extracted_character_count=extracted_character_count,
    )
    return ParsedDocument(
        metadata=metadata,
        storage_key=f"{generated_id}.pdf",
        file_bytes=file_bytes,
        chunks=chunks,
    )
