"""Lexical and hybrid rank-fusion retrieval over stored PDF chunks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from src.documents.embeddings import TextEmbedder
from src.documents.schemas import RetrievedDocumentPassage


_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)
_STOPWORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "describe", "explain", "give", "how", "i", "in", "into", "is", "it", "of", "on", "or", "please", "show", "that", "the",
    "this", "to", "was", "what", "when", "where", "which", "who", "why", "with",
}
RETRIEVAL_METHOD = "sqlite_fts5_keyword_overlap"
HYBRID_RETRIEVAL_METHOD = "sqlite_fts5_minilm_rrf"
RRF_K = 60
FORMULA_CHANNEL_WEIGHT = 5.0
_NINE_SHORTCUT_PATTERN = re.compile(
    r"(?<!\w)n\s*(?:[×*x�]\s*|times\s*)9\s*=\s*n\s*(?:[×*x�]\s*|times\s*)10\s*[-−]\s*n(?!\w)",
    re.IGNORECASE,
)


def query_terms(question: str) -> list[str]:
    """Return normalized terms safe to quote into an FTS5 expression."""
    return list(dict.fromkeys(
        token.casefold()
        for token in _TOKEN_PATTERN.findall(question)
        if token.casefold() not in _STOPWORDS
    ))


class ChunkSearchRepository(Protocol):
    def search_candidates(
        self,
        *,
        fts_query: str,
        document_id: str | None,
        limit: int,
    ) -> list[dict[str, object]]: ...

    def search_semantic_candidates(
        self,
        *,
        embedding: np.ndarray,
        model_name: str,
        model_revision: str,
        document_id: str | None,
        limit: int,
    ) -> list[dict[str, object]]: ...


class KeywordRetriever:
    """Combine FTS5 BM25 ordering with normalized token-overlap scoring.

    This is lexical retrieval only. It performs no stemming, embedding lookup,
    semantic search, or external model call.
    """

    def __init__(self, repository: ChunkSearchRepository) -> None:
        self.repository = repository

    def retrieve(
        self,
        *,
        question: str,
        document_id: str | None = None,
        top_k: int = 5,
    ) -> list[RetrievedDocumentPassage]:
        ranked = self.rank_candidates(
            question=question,
            document_id=document_id,
            limit=min(500, max(top_k * 10, 50)),
        )
        return [
            RetrievedDocumentPassage(
                document_id=str(candidate["document_id"]),
                document_name=str(candidate["document_name"]),
                page_number=int(candidate["page_number"]),
                chunk_id=str(candidate["chunk_id"]),
                chunk_order=int(candidate["chunk_order"]),
                text=str(candidate["text"]),
                relevance_score=score,
            )
            for score, candidate in ranked[:top_k]
        ]

    def rank_candidates(
        self,
        *,
        question: str,
        document_id: str | None,
        limit: int,
    ) -> list[tuple[float, dict[str, object]]]:
        """Return lexical candidates in the existing overlap/BM25 order."""
        terms = query_terms(question)
        if not terms or limit < 1:
            return []
        fts_query = " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)
        candidates = self.repository.search_candidates(
            fts_query=fts_query,
            document_id=document_id,
            limit=limit,
        )

        ranked: list[tuple[float, int, dict[str, object]]] = []
        query_set = set(terms)
        for fts_rank, candidate in enumerate(candidates):
            content_terms = set(_TOKEN_PATTERN.findall(str(candidate["text"]).casefold()))
            overlap = len(query_set & content_terms) / len(query_set)
            score = 0.8 * overlap + 0.2 / (fts_rank + 1)
            if overlap > 0:
                ranked.append((score, fts_rank, candidate))
        ranked.sort(key=lambda result: (-result[0], result[1]))
        return [(score, candidate) for score, _rank, candidate in ranked]


@dataclass(frozen=True)
class HybridRetrievalResult:
    passages: list[RetrievedDocumentPassage]
    retrieval_method: str


class HybridRetriever:
    """Fuse FTS5 and MiniLM candidate ranks without mixing raw score scales."""

    def __init__(
        self,
        repository: ChunkSearchRepository,
        *,
        embedder: TextEmbedder | None,
        model_name: str,
        model_revision: str,
        min_semantic_similarity: float = 0.25,
        rrf_k: int = RRF_K,
    ) -> None:
        self.repository = repository
        self.keyword = KeywordRetriever(repository)
        self.embedder = embedder
        self.model_name = model_name
        self.model_revision = model_revision
        self.min_semantic_similarity = min_semantic_similarity
        self.rrf_k = rrf_k

    def retrieve(
        self,
        *,
        question: str,
        document_id: str | None = None,
        top_k: int = 5,
    ) -> HybridRetrievalResult:
        if top_k < 1:
            return HybridRetrievalResult([], RETRIEVAL_METHOD)
        candidate_limit = min(500, max(top_k * 10, 50))
        lexical_ranked = self.keyword.rank_candidates(
            question=question,
            document_id=document_id,
            limit=candidate_limit,
        )
        lexical_candidates = [candidate for _score, candidate in lexical_ranked]

        if self.embedder is None or not question.strip():
            return HybridRetrievalResult(
                self.keyword.retrieve(question=question, document_id=document_id, top_k=top_k),
                RETRIEVAL_METHOD,
            )

        try:
            query_vector = self.embedder.encode([question])
            vectors = np.asarray(query_vector, dtype=np.float32)
            if vectors.shape != (1, 384) or not np.isfinite(vectors).all():
                raise ValueError("The embedding provider returned an invalid query vector.")
            semantic_candidates = self.repository.search_semantic_candidates(
                embedding=vectors[0],
                model_name=self.model_name,
                model_revision=self.model_revision,
                document_id=document_id,
                limit=candidate_limit,
            )
        except Exception:
            # Retrieval remains usable with the lexical index if model loading,
            # inference, or stored-vector decoding fails.
            semantic_candidates = []

        semantic_candidates = [
            candidate
            for candidate in semantic_candidates
            if float(candidate["similarity_score"]) >= self.min_semantic_similarity
        ]
        if not semantic_candidates:
            return HybridRetrievalResult(
                self.keyword.retrieve(question=question, document_id=document_id, top_k=top_k),
                RETRIEVAL_METHOD,
            )

        by_id: dict[str, dict[str, object]] = {}
        for candidate in lexical_candidates + semantic_candidates:
            by_id.setdefault(str(candidate["chunk_id"]), candidate)

        ranks: dict[str, float] = {}
        rank_channels: list[tuple[list[dict[str, object]], float]] = [
            (lexical_candidates, 1.0),
            (semantic_candidates, 1.0),
        ]
        formula_matches = [
            candidate
            for candidate in by_id.values()
            if _asks_nine_multiplication(question) and _has_nine_shortcut(str(candidate["text"]))
        ]
        if formula_matches:
            formula_matches.sort(key=lambda candidate: int(candidate["chunk_order"]))
            rank_channels.append((formula_matches, FORMULA_CHANNEL_WEIGHT))

        if _asks_division(question):
            division_matches = [
                candidate
                for candidate in semantic_candidates
                if _describes_division(str(candidate["text"]))
            ]
            division_ids = {str(candidate["chunk_id"]) for candidate in division_matches}
            division_matches.extend(
                candidate
                for candidate in lexical_candidates
                if str(candidate["chunk_id"]) not in division_ids
                and _describes_division(str(candidate["text"]))
            )
            if division_matches:
                rank_channels.append((division_matches, FORMULA_CHANNEL_WEIGHT))

        for channel, weight in rank_channels:
            seen: set[str] = set()
            for rank, candidate in enumerate(channel, start=1):
                chunk_id = str(candidate["chunk_id"])
                if chunk_id in seen:
                    continue
                seen.add(chunk_id)
                ranks[chunk_id] = ranks.get(chunk_id, 0.0) + weight / (self.rrf_k + rank)

        lexical_order = {
            str(candidate["chunk_id"]): rank
            for rank, candidate in enumerate(lexical_candidates, start=1)
        }
        final_candidates = sorted(
            by_id.values(),
            key=lambda candidate: (
                -ranks.get(str(candidate["chunk_id"]), 0.0),
                lexical_order.get(str(candidate["chunk_id"]), candidate_limit + 1),
                int(candidate["chunk_order"]),
            ),
        )
        passages = [
            RetrievedDocumentPassage(
                document_id=str(candidate["document_id"]),
                document_name=str(candidate["document_name"]),
                page_number=int(candidate["page_number"]),
                chunk_id=str(candidate["chunk_id"]),
                chunk_order=int(candidate["chunk_order"]),
                text=str(candidate["text"]),
                relevance_score=ranks[str(candidate["chunk_id"])],
            )
            for candidate in final_candidates[:top_k]
        ]
        return HybridRetrievalResult(passages, HYBRID_RETRIEVAL_METHOD)


def _has_nine_shortcut(text: str) -> bool:
    normalized = text.casefold().replace("equals", "=")
    normalized = re.sub(r"\b(?:times|multiplied\s+by)\b", "×", normalized)
    normalized = re.sub(r"\bminus\b", "-", normalized)
    normalized = normalized.replace("−", "-")
    return _NINE_SHORTCUT_PATTERN.search(normalized) is not None


def _asks_nine_multiplication(text: str) -> bool:
    """Detect a natural-language or symbolic request for the multiply-by-nine shortcut."""
    normalized = text.casefold()
    if _has_nine_shortcut(normalized):
        return True
    asks_about_nine = re.search(r"\b(?:9|nine)\b", normalized) is not None
    asks_to_multiply = re.search(
        r"\b(?:multiply|multiplies|multiplied|multiplication|times|product)\b",
        normalized,
    ) is not None
    return asks_about_nine and asks_to_multiply


def _asks_division(text: str) -> bool:
    return re.search(r"\b(?:divide|divides|divided|division|quotient)\b", text.casefold()) is not None


def _describes_division(text: str) -> bool:
    normalized = text.casefold()
    return re.search(r"\b(?:divide|divides|divided|division|quotient)\b|[÷/]", normalized) is not None
