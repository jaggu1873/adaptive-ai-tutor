"""HTTP endpoints for learner event ingestion and retrieval."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from src.events.repository import DuplicateEventIDError, EventRepository
from src.events.schemas import LearnerInteractionEvent
from src.events.service import EventService


router = APIRouter(tags=["Learner events"])


def get_event_service() -> EventService:
    """Resolve the configured database path for each request."""
    return EventService(EventRepository())


@router.post(
    "/events",
    response_model=LearnerInteractionEvent,
    status_code=status.HTTP_201_CREATED,
)
def ingest_event(
    event: LearnerInteractionEvent,
    service: Annotated[EventService, Depends(get_event_service)],
) -> LearnerInteractionEvent:
    try:
        return service.ingest(event)
    except DuplicateEventIDError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="event_id already exists.",
        ) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not persist interaction event.",
        ) from error


@router.get("/events/{student_id}", response_model=list[LearnerInteractionEvent])
def get_student_events(
    student_id: Annotated[str, Path(min_length=1, max_length=128)],
    service: Annotated[EventService, Depends(get_event_service)],
    concept_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[LearnerInteractionEvent]:
    if not student_id.strip() or (concept_id is not None and not concept_id.strip()):
        raise HTTPException(status_code=422, detail="Identifiers must not be blank.")
    try:
        return service.get_for_student(
            student_id.strip(),
            concept_id=concept_id.strip() if concept_id is not None else None,
            limit=limit,
        )
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not retrieve interaction events.",
        ) from error
