"""Validated request and response schemas for adaptive teaching content."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Annotated


InterventionCategory = Literal[
    "FOUNDATIONAL_SUPPORT",
    "GUIDED_PRACTICE",
    "ADVANCED_PRACTICE",
]
NonEmptyId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class RecommendationContext(BaseModel):
    """Structured recommendation produced by the Role 3 ``/recommend`` API."""

    model_config = ConfigDict(extra="forbid")

    student_id: NonEmptyId | None = None
    concept_id: NonEmptyId | None = None
    mastery_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    mastery_percentage: float = Field(ge=0, le=100, allow_inf_nan=False)
    intervention_category: InterventionCategory
    recommended_action: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    recommendation_reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]
    suggested_activity: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    next_step: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ContentGenerationRequest(BaseModel):
    """Lesson question, source material, and Role 3 recommendation."""

    model_config = ConfigDict(extra="forbid")

    student_id: NonEmptyId
    concept_id: NonEmptyId
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    source_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50000)]
    recommendation: RecommendationContext

    @model_validator(mode="after")
    def recommendation_ids_match_request(self):
        """If Role 3 identity fields are present, keep them tied to this request."""
        if (
            self.recommendation.student_id is not None
            and self.recommendation.student_id != self.student_id
        ):
            raise ValueError("recommendation student_id must match request student_id")
        if (
            self.recommendation.concept_id is not None
            and self.recommendation.concept_id != self.concept_id
        ):
            raise ValueError("recommendation concept_id must match request concept_id")
        return self


class RetrievedPassage(BaseModel):
    source_reference: str
    text: str
    relevance_score: float = Field(ge=0)


class ContentGenerationResponse(BaseModel):
    student_id: str
    concept_id: str
    intervention_category: InterventionCategory
    teaching_strategy: str
    explanation: str
    worked_example: str
    practice_question: str
    hint: str
    retrieved_passages: list[RetrievedPassage]
    generation_mode: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
