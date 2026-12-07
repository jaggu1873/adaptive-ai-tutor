"""Page-local sentence-aware chunking with word-boundary overlap fallback."""

from __future__ import annotations

import re


def chunk_page_text(text: str, *, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    """Split page text near sentence or paragraph boundaries when practical.

    Mathematical expressions stay with their sentence. Very long sentences
    fall back to the previous word-boundary chunking behavior.
    """
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive.")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size.")

    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []

    # Do not split at a decimal point or an abbreviation-like period. PDF
    # extraction commonly removes paragraph breaks, so sentence boundaries are
    # the dependable structure available for most source pages.
    sentence_boundaries = [
        match.end()
        for match in re.finditer(r"(?<=[.!?])\s+(?=[A-Z\"'(])", normalized)
    ]
    sentence_boundaries.append(len(normalized))

    chunks: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(start + chunk_size, len(normalized))
        if end < len(normalized):
            sentence_end = max(
                (boundary for boundary in sentence_boundaries if start < boundary <= end),
                default=0,
            )
            if sentence_end > start:
                end = sentence_end
            else:
                whitespace = normalized.rfind(" ", start, end)
                if whitespace > start:
                    end = whitespace

        chunks.append(normalized[start:end].strip())
        if end == len(normalized):
            break

        next_start = max(start + 1, end - overlap)
        sentence_start = min(
            (boundary for boundary in sentence_boundaries if boundary >= next_start and boundary < end),
            default=0,
        )
        if sentence_start > start:
            next_start = sentence_start
        if normalized[next_start] == " ":
            next_start += 1
        elif next_start != sentence_start:
            previous_space = normalized.rfind(" ", start, next_start)
            if previous_space >= start:
                next_start = previous_space + 1
        start = next_start

    return chunks
