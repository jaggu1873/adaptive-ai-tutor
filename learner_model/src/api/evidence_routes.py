"""Evidence snapshots built from server-verified assessment events."""

from __future__ import annotations

from typing import Annotated, Any

import numpy as np
from fastapi import APIRouter, HTTPException, Path, Request, status
from pydantic import BaseModel

from src.events.learner_features import ROLE3_FEATURE_ORDER, extract_learner_features
from src.documents.settings import DocumentSettings
from src.events.repository import event_repository_for_documents


router = APIRouter(prefix="/learners", tags=["Role 3 learner evidence"])


class LearnerEvidenceResponse(BaseModel):
    student_id: str
    concept_id: str
    feature_order: list[str]
    features: dict[str, float | None]
    observation_counts: dict[str, int]
    available: dict[str, bool]
    target_only_evidence: dict[str, float | None]
    target_only_counts: dict[str, int]
    recommendation_supported: bool
    recommendation_unavailable_reason: str | None
    recommendation_payload: dict[str, Any] | None


@router.get("/{student_id}/concepts/{concept_id}/evidence", response_model=LearnerEvidenceResponse)
def get_learner_evidence(
    student_id: Annotated[str, Path(min_length=1, max_length=128)],
    concept_id: Annotated[str, Path(min_length=1, max_length=128)],
    request: Request,
) -> LearnerEvidenceResponse:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Model is not loaded.")
    if tuple(runtime.feature_order) != ROLE3_FEATURE_ORDER:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The loaded model feature order does not match the Role 3 learner evidence contract.",
        )

    event_repository = event_repository_for_documents(DocumentSettings.from_environment().database_path)
    events = event_repository.get_verified_for_student(student_id, concept_id=concept_id)
    evidence = extract_learner_features(events, student_id=student_id, concept_id=concept_id)
    if concept_id not in runtime.concept_mapping:
        return LearnerEvidenceResponse(
            **evidence,
            recommendation_supported=False,
            recommendation_unavailable_reason="This concept is not in the trained Role 3 concept mapping.",
            recommendation_payload=None,
        )

    observed_count = sum(
        evidence["observation_counts"].get(name, 0)
        for name in ROLE3_FEATURE_ORDER
        if name != "retry_observation_available"
    )
    if observed_count == 0:
        return LearnerEvidenceResponse(
            **evidence,
            recommendation_supported=True,
            recommendation_unavailable_reason="No server-verified assessment observations are available yet.",
            recommendation_payload=None,
        )

    medians = np.asarray(runtime.imputer.statistics_, dtype=np.float64)
    if medians.shape != (len(ROLE3_FEATURE_ORDER),) or not np.isfinite(medians).all():
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The saved learner preprocessor has an invalid feature contract.",
        )

    recommendation_payload: dict[str, Any] = {
        "student_id": student_id,
        "concept_id": concept_id,
    }
    for index, name in enumerate(ROLE3_FEATURE_ORDER):
        value = evidence["features"][name]
        recommendation_payload[name] = float(medians[index]) if value is None else value

    return LearnerEvidenceResponse(
        **evidence,
        recommendation_supported=True,
        recommendation_unavailable_reason=None,
        recommendation_payload=recommendation_payload,
    )
