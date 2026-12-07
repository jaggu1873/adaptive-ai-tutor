"""Validated API and model-output contracts for document-grounded teaching."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from typing_extensions import Annotated

from src.content.schemas import RecommendationContext
from src.documents.schemas import DocumentId


TeachingMode = Literal["explain", "ask", "practice"]
AssessmentStage = Literal["diagnostic", "practice", "transfer", "delayed"]
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TeachingId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class TeachingRequest(BaseModel):
    """Request a teaching response grounded in indexed PDF passages."""

    model_config = ConfigDict(extra="forbid")

    student_id: TeachingId
    concept_id: TeachingId
    mode: TeachingMode
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    document_id: DocumentId | None = None
    top_k: int = Field(default=5, ge=1, le=10)
    practice_question_count: int = Field(default=3, ge=1, le=10)
    recommendation: RecommendationContext | None = None

    @model_validator(mode="after")
    def recommendation_matches_request(self):
        if (
            self.recommendation is not None
            and self.recommendation.student_id is not None
            and self.recommendation.student_id != self.student_id
        ):
            raise ValueError("recommendation student_id must match request student_id")
        if (
            self.recommendation is not None
            and self.recommendation.concept_id is not None
            and self.recommendation.concept_id != self.concept_id
        ):
            raise ValueError("recommendation concept_id must match request concept_id")
        return self


class PracticeAssessmentRequest(TeachingRequest):
    """Teaching request fields accepted only by the assessment endpoint."""

    assessment_stage: AssessmentStage = "practice"


class TeachingContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_idea: NonEmptyText | None = None
    answer: NonEmptyText | None = None
    explanation: NonEmptyText
    steps: list[NonEmptyText] = Field(default_factory=list, max_length=12)
    worked_example: NonEmptyText | None = None
    common_mistake: NonEmptyText | None = None


class TeachingPracticeDraftQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: NonEmptyText = Field(
        description=(
            "A question stem without numeric operands or arithmetic symbols when arithmetic_expression "
            "is set; the API appends the displayed expression."
        )
    )
    arithmetic_expression: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    ] | None = Field(
        description=(
            "Required key, either null for a conceptual item or a safe numeric expression using "
            "only literals, parentheses, unary signs, +, -, *, and /."
        )
    )
    answer: NonEmptyText = Field(description="Plain answer only, without brackets or surrounding prose.")
    explanation: NonEmptyText
    citations: list[TeachingId] = Field(min_length=1, max_length=10)
    question_type: Literal["multiple_choice", "numeric", "calculation", "short_text", "conceptual"] | None = None
    options: list[NonEmptyText] = Field(default_factory=list, max_length=6)

    @field_validator("arithmetic_expression", mode="before")
    @classmethod
    def normalize_null_expression(cls, value):
        # Small local models sometimes serialize JSON null as the string "null".
        # Normalize only that nullable sentinel; other malformed expressions still fail verification.
        if isinstance(value, str) and value.strip().casefold() == "null":
            return None
        return value


class TeachingPracticeQuestion(TeachingPracticeDraftQuestion):
    answer_verified: bool | None = None
    misconception_options: dict[NonEmptyText, TeachingId] = Field(default_factory=dict, exclude=True)
    question_type: Literal["multiple_choice", "numeric", "calculation", "short_text", "conceptual"] | None = Field(default=None, exclude=True)
    options: list[NonEmptyText] = Field(default_factory=list, max_length=6, exclude=True)


class TeachingDraft(BaseModel):
    """Strict structured JSON expected from Ollama before source validation."""

    model_config = ConfigDict(extra="forbid")

    content: TeachingContent
    citations: list[TeachingId] = Field(min_length=1, max_length=10)
    practice_questions: list[TeachingPracticeDraftQuestion] = Field(default_factory=list, max_length=10)


class AskContentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: NonEmptyText
    explanation: NonEmptyText


class AskDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: AskContentDraft
    citations: list[TeachingId] = Field(min_length=1, max_length=10)
    practice_questions: list[TeachingPracticeDraftQuestion] = Field(default_factory=list, max_length=0)


class ExplainContentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_idea: NonEmptyText
    explanation: NonEmptyText
    steps: list[NonEmptyText] = Field(min_length=1, max_length=12)
    worked_example: NonEmptyText
    common_mistake: NonEmptyText | None


class ExplainDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: ExplainContentDraft
    citations: list[TeachingId] = Field(min_length=1, max_length=10)
    practice_questions: list[TeachingPracticeDraftQuestion] = Field(default_factory=list, max_length=0)


class PracticeContentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_idea: NonEmptyText | None
    explanation: NonEmptyText


class PracticeDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: PracticeContentDraft
    citations: list[TeachingId] = Field(min_length=1, max_length=10)
    practice_questions: list[TeachingPracticeDraftQuestion] = Field(min_length=1, max_length=10)


class TeachingSource(BaseModel):
    document_id: DocumentId
    document_name: str
    page_number: int = Field(ge=1)
    chunk_id: TeachingId
    excerpt: str


class TeachingResponse(BaseModel):
    student_id: str
    concept_id: str
    mode: TeachingMode
    intervention_category: str | None
    content: TeachingContent
    practice_questions: list[TeachingPracticeQuestion]
    citations: list[str]
    sources: list[TeachingSource]
    retrieval_method: str
    insufficient_context: bool
    generation_mode: str


_DRAFT_MODELS = {
    "explain": ExplainDraft,
    "ask": AskDraft,
    "practice": PracticeDraft,
}


def draft_json_schema(mode: TeachingMode) -> dict[str, object]:
    """Return the strict Ollama output schema for one teaching mode."""
    return _DRAFT_MODELS[mode].model_json_schema()
