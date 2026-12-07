"""Pydantic v2 schema for learner interaction events."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator
from typing_extensions import Annotated


EventType = Literal[
    "question_started",
    "practice_test_started",
    "question_viewed",
    "question_revisited",
    "answer_changed",
    "answer_submitted",
    "test_submitted",
    "test_abandoned",
    "hint_requested",
    "lesson_opened",
    "lesson_step_viewed",
    "lesson_step_completed",
    "audio_started",
    "audio_paused",
    "audio_resumed",
    "audio_replayed",
    "lesson_navigated_away",
    "full_answer_requested",
    "explanation_submitted",
    "transfer_attempted",
    "delayed_assessment_submitted",
    "lesson_completed",
]
AssessmentQuestionType = Literal["diagnostic", "practice", "transfer", "delayed"]
EventIdentifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
MisconceptionCategory = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class LearnerInteractionEvent(BaseModel):
    """A single interaction event; optional observations remain nullable."""

    model_config = ConfigDict(extra="forbid")

    event_id: EventIdentifier
    student_id: EventIdentifier
    concept_id: EventIdentifier
    event_type: EventType
    question_id: EventIdentifier | None = None
    attempt_number: int | None = Field(default=None, ge=1, le=1000, strict=True)
    is_correct: StrictBool | None = None
    used_hint: StrictBool | None = None
    question_type: AssessmentQuestionType | None = None
    independent_attempt: StrictBool | None = None
    misconception_assessed: StrictBool | None = None
    misconception_category: MisconceptionCategory | None = None
    evaluation_score: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    hint_level: int | None = Field(default=None, ge=1, le=3, strict=True)
    is_verified: StrictBool = False
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000, strict=True)
    confidence: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    response_text: Annotated[str, StringConstraints(max_length=10000)] | None = None
    timestamp: datetime

    @field_validator("timestamp")
    @classmethod
    def require_timezone_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        return value.astimezone(timezone.utc)
