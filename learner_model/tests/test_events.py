from datetime import datetime, timezone
import sqlite3

from fastapi.testclient import TestClient
import pytest

from src.api.event_routes import get_event_service
from src.api.main import app
from src.events.repository import DuplicateEventIDError, EventRepository
from src.events.schemas import LearnerInteractionEvent
from src.events.service import EventService


def event_payload(event_id="event-1", student_id="student-1", concept_id="artificial_neuron"):
    return {
        "event_id": event_id,
        "student_id": student_id,
        "concept_id": concept_id,
        "event_type": "answer_submitted",
        "question_id": "question-1",
        "attempt_number": 1,
        "is_correct": True,
        "used_hint": False,
        "confidence": 75.0,
        "duration_ms": 18300,
        "response_text": "The neuron combines input values.",
        "timestamp": "2026-12-06T10:30:00Z",
    }


def test_event_database_initializes_automatically(tmp_path):
    database_path = tmp_path / "new" / "events.sqlite3"
    repository = EventRepository(database_path)
    repository.initialize()

    assert database_path.is_file()
    with sqlite3.connect(database_path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='learner_events'"
        ).fetchone()
    assert table == ("learner_events",)


def test_event_persists_across_repository_connections(tmp_path):
    database_path = tmp_path / "events.sqlite3"
    event = LearnerInteractionEvent.model_validate(event_payload())
    stored = EventService(EventRepository(database_path)).ingest(event)

    restored = EventRepository(database_path).get_for_student("student-1")
    assert restored == [stored]
    assert stored.response_text is None
    assert stored.is_correct is None
    assert restored[0].response_text is None
    assert restored[0].is_correct is None
    assert restored[0].duration_ms == 18300
    assert restored[0].timestamp == datetime(2026, 12, 6, 10, 30, tzinfo=timezone.utc)


def test_duplicate_event_id_is_not_overwritten(tmp_path):
    repository = EventRepository(tmp_path / "events.sqlite3")
    original = LearnerInteractionEvent.model_validate(event_payload())
    repository.insert(original)
    duplicate = LearnerInteractionEvent.model_validate(
        event_payload(student_id="other-student")
    )

    with pytest.raises(DuplicateEventIDError):
        repository.insert(duplicate)
    assert repository.get_for_student("student-1") == [original]
    assert repository.get_for_student("other-student") == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event_type", "unknown_event"),
        ("confidence", 101),
        ("attempt_number", 0),
        ("timestamp", "2026-12-06T10:30:00"),
    ],
)
def test_invalid_event_data_is_rejected(field, value):
    payload = event_payload()
    payload[field] = value
    with pytest.raises(ValueError):
        LearnerInteractionEvent.model_validate(payload)


def test_student_and_concept_filters_and_empty_results(tmp_path):
    repository = EventRepository(tmp_path / "events.sqlite3")
    repository.insert(LearnerInteractionEvent.model_validate(event_payload("e1")))
    repository.insert(
        LearnerInteractionEvent.model_validate(
            event_payload("e2", student_id="student-1", concept_id="activation_function")
        )
    )
    repository.insert(
        LearnerInteractionEvent.model_validate(
            event_payload("e3", student_id="student-2")
        )
    )

    assert [event.event_id for event in repository.get_for_student("student-1")] == ["e1", "e2"]
    assert [
        event.event_id
        for event in repository.get_for_student(
            "student-1", concept_id="activation_function"
        )
    ] == ["e2"]
    assert repository.get_for_student("student-with-no-events") == []


@pytest.fixture(scope="module")
def event_client(tmp_path_factory):
    database_path = tmp_path_factory.mktemp("event-api") / "events.sqlite3"
    app.dependency_overrides[get_event_service] = lambda: EventService(
        EventRepository(database_path)
    )
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_event_service, None)


def test_post_events_persists_and_returns_event(event_client):
    response = event_client.post("/events", json=event_payload("api-event-1"))
    assert response.status_code == 201
    assert response.json()["event_id"] == "api-event-1"
    assert response.json()["confidence"] == 75.0
    assert response.json()["duration_ms"] == 18300
    assert response.json()["response_text"] is None
    assert response.json()["is_correct"] is None


def test_post_events_duplicate_returns_conflict(event_client):
    payload = event_payload("api-duplicate")
    assert event_client.post("/events", json=payload).status_code == 201
    assert event_client.post("/events", json=payload).status_code == 409


def test_get_events_returns_student_and_concept_filtered_events(event_client):
    event_client.post("/events", json=event_payload("api-list-a", "list-student"))
    event_client.post(
        "/events",
        json=event_payload("api-list-b", "list-student", "activation_function"),
    )
    event_client.post("/events", json=event_payload("api-list-c", "other-student"))

    all_events = event_client.get("/events/list-student")
    assert all_events.status_code == 200
    assert {event["event_id"] for event in all_events.json()} == {"api-list-a", "api-list-b"}

    concept_events = event_client.get(
        "/events/list-student", params={"concept_id": "activation_function"}
    )
    assert [event["event_id"] for event in concept_events.json()] == ["api-list-b"]


def test_get_events_empty_results_and_invalid_post(event_client):
    assert event_client.get("/events/no-events-yet").json() == []
    invalid = event_payload("api-invalid")
    invalid["confidence"] = -1
    assert event_client.post("/events", json=invalid).status_code == 422
