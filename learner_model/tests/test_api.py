from fastapi.testclient import TestClient
import pytest

from src.api.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def valid_payload(concept_id="activation_function"):
    return {
        "student_id": "demo_student_01",
        "concept_id": concept_id,
        "diagnostic_accuracy": 0.7,
        "practice_accuracy": 0.8,
        "avg_confidence": 0.65,
        "confidence_calibration_error": 0.2,
        "explain_back_score": 0.75,
        "misconception_rate": 0.1,
        "independent_attempt_rate": 0.8,
        "hint_usage_rate": 0.2,
        "independent_retry_success": 0.6,
        "retry_observation_available": 1,
    }


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["checkpoint_loaded"] is True
    assert response.json()["model"] == "LearnerMasteryANN"


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:5174"])
def test_cors_allows_vite_frontend_origins(client, origin):
    response = client.options(
        "/recommend",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "content-type" in response.headers["access-control-allow-headers"].lower()


def test_cors_does_not_allow_arbitrary_origins(client):
    response = client.options(
        "/recommend",
        headers={
            "Origin": "http://example.invalid",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "concept_id",
    ["activation_function", "artificial_neuron", "backpropagation"],
)
def test_valid_prediction_for_each_concept(client, concept_id):
    response = client.post("/predict", json=valid_payload(concept_id))
    assert response.status_code == 200
    result = response.json()
    assert result["student_id"] == "demo_student_01"
    assert result["concept_id"] == concept_id
    assert 0.0 <= result["mastery_score"] <= 1.0
    assert 0.0 <= result["mastery_percentage"] <= 100.0
    assert result["mastery_percentage"] == pytest.approx(
        result["mastery_score"] * 100.0
    )
    assert result["model"] == "LearnerMasteryANN"


def test_missing_feature_is_rejected(client):
    payload = valid_payload()
    del payload["avg_confidence"]
    response = client.post("/predict", json=payload)
    assert response.status_code == 422
    assert any(error["loc"][-1] == "avg_confidence" for error in response.json()["detail"])


def test_invalid_concept_is_rejected(client):
    response = client.post("/predict", json=valid_payload("unknown_concept"))
    assert response.status_code == 422
    assert "Unsupported concept_id" in response.json()["detail"]


def test_feature_outside_normalized_range_is_rejected(client):
    payload = valid_payload()
    payload["practice_accuracy"] = 1.1
    response = client.post("/predict", json=payload)
    assert response.status_code == 422


def test_recommend_endpoint_returns_prediction_and_intervention(client):
    response = client.post("/recommend", json=valid_payload())
    assert response.status_code == 200
    result = response.json()
    assert result["student_id"] == "demo_student_01"
    assert result["concept_id"] == "activation_function"
    assert 0.0 <= result["mastery_score"] <= 1.0
    assert 0.0 <= result["mastery_percentage"] <= 100.0
    assert result["intervention_category"] in {
        "FOUNDATIONAL_SUPPORT",
        "GUIDED_PRACTICE",
        "ADVANCED_PRACTICE",
    }
    assert result["recommended_action"]
    assert result["recommendation_reason"]
    assert result["suggested_activity"]
    assert result["next_step"]


def test_recommend_endpoint_rejects_missing_and_invalid_inputs(client):
    missing_feature = valid_payload()
    del missing_feature["misconception_rate"]
    assert client.post("/recommend", json=missing_feature).status_code == 422

    invalid_feature = valid_payload()
    invalid_feature["misconception_rate"] = 1.5
    assert client.post("/recommend", json=invalid_feature).status_code == 422

    invalid_concept = valid_payload("not_a_supported_concept")
    assert client.post("/recommend", json=invalid_concept).status_code == 422
