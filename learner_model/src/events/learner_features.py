"""Build runtime learner evidence with the existing Role 3 snapshot formulas."""

from __future__ import annotations

from typing import Any

import pandas as pd

from src.data.snapshot_generator import generate_snapshots
from src.events.schemas import LearnerInteractionEvent


# This order is the trained ANN's ten-value feature contract, not the wider
# training snapshot (which also contains transfer and delayed-recall targets).
ROLE3_FEATURE_ORDER = (
    "diagnostic_accuracy",
    "practice_accuracy",
    "avg_confidence",
    "confidence_calibration_error",
    "explain_back_score",
    "misconception_rate",
    "independent_attempt_rate",
    "hint_usage_rate",
    "independent_retry_success",
    "retry_observation_available",
)

TARGET_ONLY_FEATURES = ("transfer_score", "delayed_recall_score")


def _event_data(event: LearnerInteractionEvent) -> dict[str, Any]:
    detected: bool | None
    if event.misconception_assessed is None:
        detected = None
    else:
        detected = event.misconception_category is not None
    return {
        "question_id": event.question_id,
        "question_type": event.question_type,
        "correct": event.is_correct,
        "confidence": event.confidence,
        "attempt_count": event.attempt_number,
        "independent_attempt": event.independent_attempt,
        "misconception_detected": detected,
        "evaluation_score": event.evaluation_score,
        "timestamp": event.timestamp.isoformat(),
    }


def extract_learner_features(
    events: list[LearnerInteractionEvent],
    *,
    student_id: str,
    concept_id: str,
) -> dict[str, Any]:
    """Aggregate verified events using ``generate_snapshots`` unchanged.

    Missing observations remain ``None``. The retry availability indicator is
    zero when no eligible independent retry exists, matching dataset_builder.
    """
    rows = [
        {
            "event_id": event.event_id,
            "student_id": event.student_id,
            "concept_id": event.concept_id,
            "event_type": event.event_type,
            "question_id": event.question_id,
            "timestamp": event.timestamp.isoformat(),
            "data": _event_data(event),
        }
        for event in events
    ]
    has_answers = any(row["event_type"] == "answer_submitted" for row in rows)
    if has_answers:
        snapshot = generate_snapshots(pd.DataFrame(rows)).iloc[0].to_dict()
        feature_values = {
            name: _finite_or_none(snapshot.get(name))
            for name in ROLE3_FEATURE_ORDER
            if name != "retry_observation_available"
        }
        retry_available = bool(snapshot.get("independent_retry_success_available", False))
        feature_values["retry_observation_available"] = float(retry_available)
        counts = {
            name: int(snapshot.get(f"{name}_count", 0) or 0)
            for name in ROLE3_FEATURE_ORDER
            if name != "retry_observation_available"
        }
        counts["retry_observation_available"] = int(retry_available)
        target_only = {
            name: _finite_or_none(snapshot.get(name))
            for name in TARGET_ONLY_FEATURES
        }
        target_counts = {
            name: int(snapshot.get(f"{name}_count", 0) or 0)
            for name in TARGET_ONLY_FEATURES
        }
    elif rows:
        feature_values = {name: None for name in ROLE3_FEATURE_ORDER}
        feature_values["retry_observation_available"] = 0.0
        counts = {name: 0 for name in ROLE3_FEATURE_ORDER}
        scored_explanations = [
            event.evaluation_score
            for event in events
            if event.event_type == "explanation_submitted" and event.evaluation_score is not None
        ]
        if scored_explanations:
            feature_values["explain_back_score"] = float(sum(scored_explanations) / len(scored_explanations))
            counts["explain_back_score"] = len(scored_explanations)
        target_only = {name: None for name in TARGET_ONLY_FEATURES}
        target_counts = {name: 0 for name in TARGET_ONLY_FEATURES}
    else:
        feature_values = {name: None for name in ROLE3_FEATURE_ORDER}
        feature_values["retry_observation_available"] = 0.0
        counts = {name: 0 for name in ROLE3_FEATURE_ORDER}
        target_only = {name: None for name in TARGET_ONLY_FEATURES}
        target_counts = {name: 0 for name in TARGET_ONLY_FEATURES}

    return {
        "student_id": student_id,
        "concept_id": concept_id,
        "feature_order": list(ROLE3_FEATURE_ORDER),
        "features": feature_values,
        "observation_counts": counts,
        "available": {
            name: feature_values[name] is not None
            for name in ROLE3_FEATURE_ORDER
        },
        "target_only_evidence": target_only,
        "target_only_counts": target_counts,
    }


def _finite_or_none(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None
