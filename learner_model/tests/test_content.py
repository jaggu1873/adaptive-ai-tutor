from fastapi.testclient import TestClient
import pytest

from src.api.main import app
from src.content.retrieval import retrieve_relevant_passages, split_passages
from src.content.schemas import ContentGenerationRequest
from src.content.service import AdaptiveContentService


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def valid_request(category="FOUNDATIONAL_SUPPORT", source_text=None):
    return {
        "student_id": "demo_student",
        "concept_id": "artificial_neuron",
        "question": "What happens to neuron inputs?",
        "source_text": source_text or (
            "An artificial neuron receives input values. Each input is multiplied by a weight.\n\n"
            "The tutor asks learners to review the source after practice."
        ),
        "recommendation": {
            "student_id": "demo_student",
            "concept_id": "artificial_neuron",
            "mastery_score": 0.32,
            "mastery_percentage": 32.0,
            "intervention_category": category,
            "recommended_action": "Give a simplified explanation and a worked example.",
            "recommendation_reason": "Mastery is below the foundational threshold.",
            "suggested_activity": "Follow a worked example.",
            "next_step": "Try one similar problem with support.",
        },
    }


def test_retrieval_ranks_relevant_passage_and_returns_reference():
    passages = retrieve_relevant_passages(
        question="What happens to neuron inputs?",
        concept_id="artificial_neuron",
        source_text=(
            "An artificial neuron receives input values. Each input is multiplied by a weight.\n\n"
            "A tutor can ask learners to review source text after practice."
        ),
    )
    assert passages
    assert "neuron" in passages[0].text.lower()
    assert passages[0].source_reference == "source_text:passage_1"
    assert passages[0].relevance_score > 0


def test_passage_splitter_keeps_long_text_in_bounded_passages():
    passages = split_passages(" ".join(["neuron input"] * 100), max_chars=120)
    assert len(passages) > 1
    assert all(len(passage) <= 120 for passage in passages)


def test_no_relevant_passage_returns_insufficiency_without_claims():
    result = AdaptiveContentService().generate(
        ContentGenerationRequest.model_validate(
            valid_request(source_text="The ocean contains salt water and marine life.")
        )
    )
    assert result.retrieved_passages == []
    assert "insufficient relevant source context" in result.explanation.lower()
    assert "not generated" in result.worked_example.lower()
    assert "not generated" in result.practice_question.lower()


@pytest.mark.parametrize(
    ("category", "expected_phrase"),
    [
        ("FOUNDATIONAL_SUPPORT", "basic terminology"),
        ("GUIDED_PRACTICE", "step-by-step"),
        ("ADVANCED_PRACTICE", "transfer/application"),
    ],
)
def test_each_intervention_category_maps_to_teaching_content(category, expected_phrase):
    request = ContentGenerationRequest.model_validate(valid_request(category))
    result = AdaptiveContentService().generate(request)
    assert result.intervention_category == category
    assert expected_phrase in result.teaching_strategy.lower()
    assert "Role 3 action" in result.teaching_strategy
    assert result.worked_example
    assert result.practice_question
    assert result.hint


@pytest.mark.parametrize(
    ("field", "value"),
    [("question", ""), ("question", "   "), ("source_text", ""), ("source_text", "  \n")],
)
def test_empty_question_or_source_is_rejected(field, value):
    payload = valid_request()
    payload[field] = value
    with pytest.raises(ValueError):
        ContentGenerationRequest.model_validate(payload)


def test_unsupported_intervention_category_is_rejected():
    payload = valid_request("NOT_A_CATEGORY")
    with pytest.raises(ValueError):
        ContentGenerationRequest.model_validate(payload)


def test_recommendation_identity_must_match_request():
    payload = valid_request()
    payload["recommendation"]["student_id"] = "different_student"
    with pytest.raises(ValueError, match="student_id must match"):
        ContentGenerationRequest.model_validate(payload)


def test_api_returns_expected_response_structure(client):
    response = client.post("/content/generate", json=valid_request())
    assert response.status_code == 200
    result = response.json()
    assert set(result) == {
        "student_id",
        "concept_id",
        "intervention_category",
        "teaching_strategy",
        "explanation",
        "worked_example",
        "practice_question",
        "hint",
        "retrieved_passages",
        "generation_mode",
    }
    assert result["generation_mode"] == "deterministic_template"
    assert result["retrieved_passages"][0]["source_reference"] == "source_text:passage_1"


def test_api_rejects_empty_text_and_unsupported_category(client):
    empty_question = valid_request()
    empty_question["question"] = " "
    assert client.post("/content/generate", json=empty_question).status_code == 422

    empty_source = valid_request()
    empty_source["source_text"] = ""
    assert client.post("/content/generate", json=empty_source).status_code == 422

    unsupported = valid_request("UNSUPPORTED")
    assert client.post("/content/generate", json=unsupported).status_code == 422


def test_api_does_not_generate_lesson_facts_without_matching_context(client):
    response = client.post(
        "/content/generate",
        json=valid_request(source_text="Ocean tides are influenced by the moon."),
    )
    assert response.status_code == 200
    result = response.json()
    assert result["retrieved_passages"] == []
    assert "insufficient relevant source context" in result["explanation"].lower()
    assert "moon" not in result["explanation"].lower()
