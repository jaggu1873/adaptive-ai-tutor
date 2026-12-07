"""Small, deterministic keyword-overlap retrieval for supplied lesson text."""

from __future__ import annotations

import re
import unicodedata

from src.content.schemas import RetrievedPassage


_STOPWORDS = {
    "a", "about", "after", "all", "also", "am", "an", "and", "any", "are",
    "as", "at", "be", "because", "been", "before", "being", "between", "both",
    "but", "by", "can", "could", "did", "do", "does", "for", "from", "had",
    "has", "have", "how", "i", "if", "in", "into", "is", "it", "its", "me",
    "more", "most", "my", "of", "on", "or", "our", "should", "so", "such",
    "than", "that", "the", "their", "them", "then", "there", "these", "this",
    "those", "to", "too", "under", "up", "using", "was", "we", "were", "what",
    "when", "where", "which", "while", "who", "why", "will", "with", "would",
    "you", "your",
}
_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def _tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return {
        token
        for token in _TOKEN_PATTERN.findall(normalized)
        if len(token) > 1 and token not in _STOPWORDS
    }


def _split_long_text(text: str, max_chars: int) -> list[str]:
    """Split overlong sentence text at word boundaries without dropping words."""
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for word in words:
        if current and current_length + len(word) + 1 > max_chars:
            chunks.append(" ".join(current))
            current = []
            current_length = 0
        current.append(word)
        current_length += len(word) + (1 if len(current) > 1 else 0)
    if current:
        chunks.append(" ".join(current))
    return chunks


def split_passages(source_text: str, max_chars: int = 700) -> list[str]:
    """Split source text into paragraph/sentence groups of useful size."""
    if max_chars < 100:
        raise ValueError("max_chars must be at least 100.")

    normalized = unicodedata.normalize("NFKC", source_text).replace("\r\n", "\n")
    paragraphs = [re.sub(r"\s+", " ", part).strip() for part in re.split(r"\n\s*\n", normalized)]
    passages: list[str] = []
    for paragraph in paragraphs:
        if not paragraph:
            continue
        sentences = [sentence.strip() for sentence in _SENTENCE_SPLIT.split(paragraph) if sentence.strip()]
        chunks: list[str] = []
        current = ""
        for sentence in sentences:
            sentence_chunks = (
                _split_long_text(sentence, max_chars)
                if len(sentence) > max_chars
                else [sentence]
            )
            for sentence_chunk in sentence_chunks:
                candidate = f"{current} {sentence_chunk}".strip()
                if current and len(candidate) > max_chars:
                    chunks.append(current)
                    current = sentence_chunk
                else:
                    current = candidate
        if current:
            chunks.append(current)
        passages.extend(chunks)
    return passages


def retrieve_relevant_passages(
    *,
    question: str,
    concept_id: str,
    source_text: str,
    limit: int = 3,
) -> list[RetrievedPassage]:
    """Rank passages by exact normalized question/concept keyword overlap.

    Question terms contribute one point per matching term; concept terms
    contribute half a point. Ties keep source order. There is no embedding,
    vector search, stemming, or semantic matching in this implementation.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1.")
    question_terms = _tokens(question)
    concept_terms = _tokens(concept_id.replace("_", " "))
    passages = split_passages(source_text)

    ranked: list[tuple[float, int, int, int, str]] = []
    for index, passage in enumerate(passages, start=1):
        passage_terms = _tokens(passage)
        question_matches = question_terms & passage_terms
        concept_matches = concept_terms & passage_terms
        score = len(question_matches) + 0.5 * len(concept_matches)
        if score > 0:
            ranked.append(
                (score, len(question_matches), len(concept_matches), index, passage)
            )

    ranked.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))
    return [
        RetrievedPassage(
            source_reference=f"source_text:passage_{index}",
            text=passage,
            relevance_score=score,
        )
        for score, _question_matches, _concept_matches, index, passage in ranked[:limit]
    ]
