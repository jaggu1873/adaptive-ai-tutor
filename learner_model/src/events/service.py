"""Application service for learner event ingestion and retrieval."""

from __future__ import annotations

from src.events.repository import EventRepository
from src.events.schemas import LearnerInteractionEvent


class EventService:
    def __init__(self, repository: EventRepository | None = None) -> None:
        self.repository = repository or EventRepository()

    def ingest(self, event: LearnerInteractionEvent) -> LearnerInteractionEvent:
        # The public event-ingestion API cannot self-assert server verification.
        updates = {"is_verified": False}
        if event.event_type in {"answer_submitted", "explanation_submitted"}:
            updates["response_text"] = None
        if event.event_type == "answer_submitted":
            # Client telemetry may describe an interaction but cannot establish grading evidence.
            updates.update(
                is_correct=None,
                independent_attempt=None,
                misconception_assessed=None,
                misconception_category=None,
                evaluation_score=None,
            )
        if updates:
            event = event.model_copy(update=updates)
        return self.repository.insert(event)

    def get_for_student(
        self,
        student_id: str,
        *,
        concept_id: str | None = None,
        limit: int = 100,
    ) -> list[LearnerInteractionEvent]:
        return self.repository.get_for_student(
            student_id,
            concept_id=concept_id,
            limit=limit,
        )
