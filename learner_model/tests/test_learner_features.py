from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from src.api.main import app
from src.events.learner_features import ROLE3_FEATURE_ORDER, extract_learner_features
from src.events.repository import EventRepository
from src.events.schemas import LearnerInteractionEvent


def make_event(event_id, event_type, *, question_id=None, **values):
    return LearnerInteractionEvent(
        event_id=event_id,
        student_id="learner-1",
        concept_id="artificial_neuron",
        event_type=event_type,
        question_id=question_id,
        timestamp=datetime(2026, 12, 1, tzinfo=timezone.utc)
        + timedelta(seconds=len(event_id)),
        **values,
    )


def test_runtime_snapshot_matches_role3_feature_contract_and_calculations():
    events = [
        make_event(
            "diag-1", "answer_submitted", question_id="d1", question_type="diagnostic",
            attempt_number=1, is_correct=True, confidence=80, independent_attempt=True,
            misconception_assessed=False,
        ),
        make_event(
            "diag-2", "answer_submitted", question_id="d2", question_type="diagnostic",
            attempt_number=1, is_correct=False, confidence=40, independent_attempt=True,
            misconception_assessed=True, misconception_category="reversed_cause_effect",
        ),
        make_event(
            "practice-1", "answer_submitted", question_id="p1", question_type="practice",
            attempt_number=1, is_correct=False, confidence=90, independent_attempt=True,
            misconception_assessed=True, misconception_category="wrong_operation",
        ),
        make_event(
            "practice-retry", "answer_submitted", question_id="p1", question_type="practice",
            attempt_number=2, is_correct=True, confidence=70, independent_attempt=True,
        ),
        make_event(
            "practice-2", "answer_submitted", question_id="p2", question_type="practice",
            attempt_number=1, is_correct=True, confidence=60, independent_attempt=False,
            misconception_assessed=False,
        ),
        make_event("hint-2", "hint_requested", question_id="p2", hint_level=1),
        make_event("explain-1", "explanation_submitted", evaluation_score=0.75),
        make_event(
            "transfer-1", "answer_submitted", question_id="t1", question_type="transfer",
            attempt_number=1, is_correct=True, independent_attempt=True,
        ),
        make_event(
            "delayed-1", "answer_submitted", question_id="r1", question_type="delayed",
            attempt_number=1, is_correct=False, independent_attempt=True,
        ),
    ]

    result = extract_learner_features(
        events,
        student_id="learner-1",
        concept_id="artificial_neuron",
    )

    assert result["feature_order"] == list(ROLE3_FEATURE_ORDER)
    values = result["features"]
    assert values["diagnostic_accuracy"] == 0.5
    assert values["practice_accuracy"] == 0.5
    assert values["avg_confidence"] == 0.675
    assert values["confidence_calibration_error"] == 0.475
    assert values["explain_back_score"] == 0.75
    assert values["misconception_rate"] == 0.5
    assert values["independent_attempt_rate"] == 0.5
    assert values["hint_usage_rate"] == 0.5
    assert values["independent_retry_success"] == 1.0
    assert values["retry_observation_available"] == 1.0
    assert result["target_only_evidence"] == {
        "transfer_score": 1.0,
        "delayed_recall_score": 0.0,
    }
    assert "transfer_score" not in result["features"]
    assert "delayed_recall_score" not in result["features"]


def test_missing_retry_and_confidence_remain_missing_not_success_or_zero():
    events = [
        make_event(
            "practice-1", "answer_submitted", question_id="p1", question_type="practice",
            attempt_number=1, is_correct=False, independent_attempt=True,
        ),
    ]
    result = extract_learner_features(
        events,
        student_id="learner-1",
        concept_id="artificial_neuron",
    )
    assert result["features"]["avg_confidence"] is None
    assert result["features"]["confidence_calibration_error"] is None
    assert result["features"]["independent_retry_success"] is None
    assert result["features"]["retry_observation_available"] == 0.0
    assert result["available"]["retry_observation_available"]


def test_no_verified_answer_events_produce_unavailable_features():
    result = extract_learner_features(
        [],
        student_id="learner-1",
        concept_id="artificial_neuron",
    )
    assert result["features"]["diagnostic_accuracy"] is None
    assert result["features"]["practice_accuracy"] is None
    assert result["features"]["retry_observation_available"] == 0.0
    assert not result["available"]["practice_accuracy"]


def test_explain_back_evidence_is_available_even_without_answer_attempts():
    result = extract_learner_features(
        [make_event("explain-only", "explanation_submitted", evaluation_score=0.7)],
        student_id="learner-1",
        concept_id="artificial_neuron",
    )
    assert result["features"]["explain_back_score"] == 0.7
    assert result["observation_counts"]["explain_back_score"] == 1
    assert result["features"]["practice_accuracy"] is None
    assert result["features"]["retry_observation_available"] == 0.0


def test_evidence_api_filters_unverified_events_and_returns_model_order(tmp_path, monkeypatch):
    database = tmp_path / "events.sqlite3"
    monkeypatch.setenv("LEARNER_EVENTS_DB_PATH", str(database))
    repository = EventRepository(database)
    repository.insert(
        make_event(
            "verified-practice", "answer_submitted", question_id="p1",
            question_type="practice", attempt_number=1, is_correct=True,
            confidence=80, independent_attempt=True,
        ),
        verified=True,
    )
    repository.insert(
        make_event(
            "unverified-practice", "answer_submitted", question_id="p2",
            question_type="practice", attempt_number=1, is_correct=False,
            confidence=0, independent_attempt=False,
        ),
        verified=False,
    )

    with TestClient(app) as client:
        response = client.get(
            "/learners/learner-1/concepts/artificial_neuron/evidence"
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["feature_order"] == list(ROLE3_FEATURE_ORDER)
    assert body["features"]["practice_accuracy"] == 1.0
    assert body["observation_counts"]["practice_accuracy"] == 1
    assert body["recommendation_payload"]["practice_accuracy"] == 1.0
    assert list(body["recommendation_payload"])[2:] == list(ROLE3_FEATURE_ORDER)


def test_evidence_api_does_not_run_ann_for_untrained_concepts(tmp_path, monkeypatch):
    monkeypatch.setenv("LEARNER_EVENTS_DB_PATH", str(tmp_path / "events.sqlite3"))
    with TestClient(app) as client:
        response = client.get("/learners/learner-1/concepts/multiplication_by_nine/evidence")
    assert response.status_code == 200
    assert response.json()["recommendation_supported"] is False
    assert response.json()["recommendation_payload"] is None
