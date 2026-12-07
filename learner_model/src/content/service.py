"""Orchestration for keyword retrieval and adaptive teaching templates."""

from __future__ import annotations

from src.content.providers import ContentProvider, DeterministicTemplateProvider
from src.content.retrieval import retrieve_relevant_passages
from src.content.schemas import ContentGenerationRequest, ContentGenerationResponse


class AdaptiveContentService:
    """Retrieve source passages and pass them to the configured provider."""

    def __init__(self, provider: ContentProvider | None = None) -> None:
        self.provider = provider or DeterministicTemplateProvider()

    def generate(self, request: ContentGenerationRequest) -> ContentGenerationResponse:
        passages = retrieve_relevant_passages(
            question=request.question,
            concept_id=request.concept_id,
            source_text=request.source_text,
        )
        return self.provider.generate(request, passages)
