"""FastAPI service for concept-wise learner mastery prediction."""

from __future__ import annotations

import json
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import torch
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Annotated


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.models.mastery_model import LearnerMasteryANN  # noqa: E402
from src.policy.adaptive_policy import recommend_intervention  # noqa: E402
from src.api.content_routes import router as content_router  # noqa: E402
from src.api.event_routes import router as event_router  # noqa: E402
from src.api.document_routes import router as document_router  # noqa: E402
from src.api.teaching_routes import router as teaching_router  # noqa: E402
from src.api.evidence_routes import router as evidence_router  # noqa: E402
from src.teaching.provider import OllamaProvider  # noqa: E402


MODEL_DIR = PROJECT_ROOT / "models"
METADATA_PATH = MODEL_DIR / "learner_mastery_ann_metadata.json"
CHECKPOINT_PATH = MODEL_DIR / "learner_mastery_ann_state_dict.pt"
PREPROCESSOR_PATH = (
    PROJECT_ROOT / "data" / "processed" / "dataset_splits" / "preprocessor.joblib"
)

NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PredictionRequest(BaseModel):
    """Raw, normalized learner feature values and the target concept."""

    model_config = ConfigDict(extra="forbid")

    student_id: NonEmptyString
    concept_id: NonEmptyString
    diagnostic_accuracy: float = Field(ge=0, le=1, allow_inf_nan=False)
    practice_accuracy: float = Field(ge=0, le=1, allow_inf_nan=False)
    avg_confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_calibration_error: float = Field(ge=0, le=1, allow_inf_nan=False)
    explain_back_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    misconception_rate: float = Field(ge=0, le=1, allow_inf_nan=False)
    independent_attempt_rate: float = Field(ge=0, le=1, allow_inf_nan=False)
    hint_usage_rate: float = Field(ge=0, le=1, allow_inf_nan=False)
    independent_retry_success: float = Field(ge=0, le=1, allow_inf_nan=False)
    retry_observation_available: float = Field(ge=0, le=1, allow_inf_nan=False)


class PredictionResponse(BaseModel):
    student_id: str
    concept_id: str
    mastery_score: float = Field(ge=0, le=1)
    mastery_percentage: float = Field(ge=0, le=100)
    model: str


class RecommendationResponse(BaseModel):
    student_id: str
    concept_id: str
    mastery_score: float = Field(ge=0, le=1)
    mastery_percentage: float = Field(ge=0, le=100)
    intervention_category: str
    recommended_action: str
    recommendation_reason: str
    suggested_activity: str
    next_step: str


@dataclass
class ModelRuntime:
    model: LearnerMasteryANN
    device: torch.device
    feature_order: list[str]
    concept_mapping: dict[str, int]
    model_name: str
    imputer: Any
    scaler: Any


def load_runtime() -> ModelRuntime:
    """Load and validate the saved model and training preprocessing once."""
    for path in (METADATA_PATH, CHECKPOINT_PATH, PREPROCESSOR_PATH):
        if not path.is_file():
            raise RuntimeError(f"Required model artifact not found: {path}")

    try:
        metadata = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
        preprocessor = joblib.load(PREPROCESSOR_PATH)
    except (json.JSONDecodeError, OSError, ValueError, KeyError) as error:
        raise RuntimeError(f"Could not load learner model artifacts: {error}") from error

    if not isinstance(metadata, dict):
        raise RuntimeError("Model metadata must be a JSON object.")
    feature_order = metadata.get("feature_order")
    concept_mapping = metadata.get("concept_mapping")
    model_name = metadata.get("model")
    architecture = metadata.get("architecture")
    if not isinstance(feature_order, list) or len(feature_order) != 10:
        raise RuntimeError("Metadata must define exactly 10 learner features.")
    if len(set(feature_order)) != 10 or not all(isinstance(name, str) for name in feature_order):
        raise RuntimeError("Metadata feature_order must contain 10 unique feature names.")
    if not isinstance(concept_mapping, dict) or len(concept_mapping) != 3:
        raise RuntimeError("Metadata must define exactly three concepts.")
    if sorted(concept_mapping.values()) != [0, 1, 2]:
        raise RuntimeError("Concept mapping indexes must be 0, 1, and 2.")
    if not isinstance(model_name, str) or not model_name:
        raise RuntimeError("Metadata must contain a model name.")
    if not isinstance(architecture, dict) or architecture.get("input_size") != 13:
        raise RuntimeError("Metadata architecture must declare a 13-value input.")
    if not isinstance(preprocessor, dict) or not {"imputer", "scaler", "feature_names"}.issubset(preprocessor):
        raise RuntimeError("Saved preprocessor must contain imputer, scaler, and feature_names.")
    if preprocessor["feature_names"] != feature_order:
        raise RuntimeError("Saved preprocessor feature order does not match model metadata.")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = LearnerMasteryANN(input_size=architecture["input_size"])
    try:
        state_dict = torch.load(CHECKPOINT_PATH, map_location=device, weights_only=True)
        model.load_state_dict(state_dict, strict=True)
    except (OSError, RuntimeError, TypeError) as error:
        raise RuntimeError(f"Could not load learner model checkpoint: {error}") from error
    model.to(device)
    model.eval()

    return ModelRuntime(
        model=model,
        device=device,
        feature_order=feature_order,
        concept_mapping=concept_mapping,
        model_name=model_name,
        imputer=preprocessor["imputer"],
        scaler=preprocessor["scaler"],
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.runtime = load_runtime()
    app.state.teaching_provider = OllamaProvider()
    try:
        yield
    finally:
        await app.state.teaching_provider.aclose()
        app.state.runtime = None
        app.state.teaching_provider = None


app = FastAPI(
    title="Learner Mastery Prediction API",
    description=(
        "Predict concept-wise learner mastery using the trained ANN. "
        "Supply the ten raw normalized learner features; the saved training "
        "imputer and scaler are applied before inference."
    ),
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(content_router)
app.include_router(event_router)
app.include_router(document_router)
app.include_router(teaching_router)
app.include_router(evidence_router)


@app.get("/health")
def health(request: Request) -> dict[str, str | bool]:
    runtime: ModelRuntime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Model is not loaded.")
    return {
        "status": "healthy",
        "model": runtime.model_name,
        "device": str(runtime.device),
        "checkpoint_loaded": True,
    }


def _predict_mastery(payload: PredictionRequest, runtime: ModelRuntime) -> PredictionResponse:
    if payload.concept_id not in runtime.concept_mapping:
        supported = ", ".join(runtime.concept_mapping)
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported concept_id. Supported concepts: {supported}.",
        )

    raw_features = np.asarray(
        [[getattr(payload, name) for name in runtime.feature_order]],
        dtype=np.float64,
    )
    # The request schema rejects missing values. Apply the exact training-fitted
    # imputer and scaler anyway, preserving the dataset builder's transform path.
    imputed_features = runtime.imputer.transform(raw_features)
    scaled_features = runtime.scaler.transform(imputed_features)
    concept_features = np.zeros((1, len(runtime.concept_mapping)), dtype=np.float32)
    concept_features[0, runtime.concept_mapping[payload.concept_id]] = 1.0
    model_input = np.concatenate(
        (np.asarray(scaled_features, dtype=np.float32), concept_features), axis=1
    )

    with torch.no_grad():
        score = float(
            runtime.model(torch.from_numpy(model_input).to(runtime.device))
            .squeeze()
            .cpu()
            .item()
        )
    if not np.isfinite(score) or not 0.0 <= score <= 1.0:
        raise HTTPException(status_code=500, detail="Model returned an invalid mastery score.")

    return PredictionResponse(
        student_id=payload.student_id,
        concept_id=payload.concept_id,
        mastery_score=score,
        mastery_percentage=score * 100.0,
        model=runtime.model_name,
    )


def _get_runtime(request: Request) -> ModelRuntime:
    runtime: ModelRuntime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Model is not loaded.")
    return runtime


@app.post("/predict", response_model=PredictionResponse)
def predict(payload: PredictionRequest, request: Request) -> PredictionResponse:
    return _predict_mastery(payload, _get_runtime(request))


@app.post("/recommend", response_model=RecommendationResponse)
def recommend(payload: PredictionRequest, request: Request) -> RecommendationResponse:
    """Predict mastery with the existing ANN, then apply the local rule policy."""
    runtime = _get_runtime(request)
    prediction = _predict_mastery(payload, runtime)
    try:
        recommendation = recommend_intervention(
            prediction.mastery_score,
            misconception_rate=payload.misconception_rate,
            hint_usage_rate=payload.hint_usage_rate,
            independent_attempt_rate=payload.independent_attempt_rate,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return RecommendationResponse(
        student_id=prediction.student_id,
        concept_id=prediction.concept_id,
        mastery_score=prediction.mastery_score,
        mastery_percentage=prediction.mastery_percentage,
        intervention_category=recommendation.intervention_category,
        recommended_action=recommendation.recommended_action,
        recommendation_reason=recommendation.recommendation_reason,
        suggested_activity=recommendation.suggested_activity,
        next_step=recommendation.next_step,
    )
