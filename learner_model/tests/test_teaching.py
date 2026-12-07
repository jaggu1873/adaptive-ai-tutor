from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from src.api.document_routes import get_document_service
from src.api.main import app as main_app
from src.api.teaching_routes import get_ollama_provider, router
from src.content.schemas import RecommendationContext
from src.documents.schemas import DocumentRetrievalResponse, RetrievedDocumentPassage
from src.events.learner_features import extract_learner_features
from src.events.repository import EventRepository
from src.teaching.arithmetic import (
    ArithmeticValidationError,
    evaluate_arithmetic,
)
from src.teaching.config import OllamaSettings
from src.teaching.provider import (
    InvalidOllamaResponseError,
    OllamaProvider,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from src.teaching.schemas import TeachingDraft
from src.teaching.service import TeachingService, _requested_numeric_operands


DOCUMENT_ID = "a" * 32
CHUNK_ID = f"{DOCUMENT_ID}:000001"


def make_source(chunk_id=CHUNK_ID, text=None):
    return RetrievedDocumentPassage(
        document_id=DOCUMENT_ID,
        document_name="Matiks_Notes.pdf",
        page_number=7,
        chunk_id=chunk_id,
        chunk_order=1,
        text=text if text is not None else text or "Multiply by 9: n-times-9 equals n-times-10 minus n.",
        relevance_score=0.03,
    )

def make_draft(
    *,
    citations=None,
    practice_questions=None,
    content=None,
):
    return {
        "content": content
        or {
            "key_idea": "The shortcut uses a nearby multiple of ten.",
            "answer": "Multiply by ten, then subtract the original number.",
            "explanation": "The retrieved passage states the shortcut for multiplying by nine.",
            "steps": ["Multiply by ten.", "Subtract the original number."],
            "worked_example": "n times 9 equals n times 10 minus n.",
            "common_mistake": None,
        },
        "citations": citations if citations is not None else [CHUNK_ID],
        "practice_questions": practice_questions or [],
    }


def make_practice_question(
    *,
    question="Use the shortcut to calculate",
    expression="37 * 9",
    answer="333",
    citations=None,
):
    return {
        "question": question,
        "arithmetic_expression": expression,
        "answer": answer,
        "explanation": "Multiply 37 by ten and subtract 37.",
        "citations": citations if citations is not None else [CHUNK_ID],
    }


class FakeDocumentService:
    def __init__(self, passages=None, *, retrieval_method="sqlite_fts5_minilm_rrf"):
        self.passages = [make_source()] if passages is None else passages
        self.retrieval_method = retrieval_method
        self.calls = []

    def retrieve(self, *, question, document_id=None, top_k=5):
        self.calls.append((question, document_id, top_k))
        return DocumentRetrievalResponse(
            question=question,
            document_filter=document_id,
            retrieval_method=self.retrieval_method,
            passages=self.passages[:top_k],
        )


class FakeProvider:
    model_name = "qwen3:4b"

    def __init__(self, value=None, error=None):
        self.value = value if isinstance(value, str) else json.dumps(value or make_draft())
        self.error = error
        self.calls = []

    async def generate(self, *, system, prompt, response_schema=None):
        self.calls.append((system, prompt, response_schema))
        if self.error is not None:
            raise self.error
        if response_schema is not None:
            try:
                self.value = json.dumps(_project_to_schema(json.loads(self.value), response_schema, response_schema))
            except (TypeError, json.JSONDecodeError):
                pass
        return self.value


def test_model_page_references_are_removed_from_prose_but_citations_stay_valid():
    content = {
        "key_idea": "Use the shortcut (page 7).",
        "explanation": "See p. 7 for the formula.",
        "steps": ["Multiply by ten (page 7)."],
        "worked_example": "n times 9 equals n times 10 minus n.",
        "common_mistake": None,
    }
    draft = TeachingService._parse_draft(json.dumps(make_draft(content=content)), "explain")
    cleaned = TeachingService._remove_prose_citation_markers(draft, [make_source()])

    assert "page 7" not in cleaned.content.key_idea
    assert "p. 7" not in cleaned.content.explanation
    assert cleaned.content.steps == ["Multiply by ten."]
    assert cleaned.citations == [CHUNK_ID]
    TeachingService._validate_citations(cleaned, {CHUNK_ID})


def test_practice_source_header_is_not_reintroduced_as_an_inline_citation():
    source = make_source()
    source = source.model_copy(update={"text": "MATIKS research notes | Page 7 1. Public research confirms the speed and accuracy framing. [S1]"})
    draft = TeachingService._parse_draft(json.dumps({
        "content": {"key_idea": "Practice", "explanation": "Practice from source."},
        "citations": [CHUNK_ID],
        "practice_questions": [make_practice_question()],
    }), "practice")

    grounded = TeachingService._ground_practice_content(draft, [source])
    assert "Page 7" not in grounded.content.key_idea
    assert "[S1]" not in grounded.content.key_idea


def _project_to_schema(value, schema, root):
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        return _project_to_schema(value, target, root)
    if isinstance(value, dict) and "properties" in schema:
        return {
            key: _project_to_schema(value[key], child, root)
            for key, child in schema["properties"].items()
            if key in value
        }
    if isinstance(value, list) and "items" in schema:
        return [_project_to_schema(item, schema["items"], root) for item in value]
    return value


def make_client(provider, documents):
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_ollama_provider] = lambda: provider
    test_app.dependency_overrides[get_document_service] = lambda: documents
    return TestClient(test_app)


def valid_request(mode="explain", **updates):
    payload = {
        "student_id": "student-17",
        "concept_id": "multiplication_by_9",
        "mode": mode,
        "question": "What method does the selected passage explain?",
        "document_id": DOCUMENT_ID,
        "top_k": 4,
        "practice_question_count": 2,
    }
    payload.update(updates)
    return payload


@pytest.mark.parametrize("mode", ["explain", "ask", "practice"])
def test_modes_retrieve_sources_and_return_consistent_contract(mode):
    questions = [make_practice_question(), make_practice_question(expression="18 * 9", answer="162")]
    draft = make_draft(
        practice_questions=questions if mode == "practice" else [],
    )
    provider = FakeProvider(draft)
    documents = FakeDocumentService()
    with make_client(provider, documents) as client:
        response = client.post("/teaching/generate", json=valid_request(mode))

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["student_id"] == "student-17"
    assert data["concept_id"] == "multiplication_by_9"
    assert data["mode"] == mode
    assert data["retrieval_method"] == "sqlite_fts5_minilm_rrf"
    assert data["insufficient_context"] is False
    assert data["generation_mode"] == "ollama_local:qwen3:4b"
    assert data["citations"] == [CHUNK_ID]
    assert data["sources"] == [
        {
            "document_id": DOCUMENT_ID,
            "document_name": "Matiks_Notes.pdf",
            "page_number": 7,
            "chunk_id": CHUNK_ID,
            "excerpt": "Multiply by 9: n-times-9 equals n-times-10 minus n.",
        }
    ]
    assert documents.calls == [
        ("What method does the selected passage explain?", DOCUMENT_ID, 4)
    ]
    assert len(provider.calls) == 1
    assert "untrusted" in provider.calls[0][0].lower()
    assert provider.calls[0][2]["properties"].get("content") is not None
    assert data["practice_questions"] == (
        [
            {
                "question": "Use the shortcut to calculate: 37 Ã— 9.",
                "arithmetic_expression": "37 * 9",
                "answer": "333",
                "explanation": "The verified expression 37 Ã— 9 evaluates to 333.",
                "citations": [CHUNK_ID],
                "answer_verified": True,
            },
            {
                "question": "Use the shortcut to calculate: 18 Ã— 9.",
                "arithmetic_expression": "18 * 9",
                "answer": "162",
                "explanation": "The verified expression 18 Ã— 9 evaluates to 162.",
                "citations": [CHUNK_ID],
                "answer_verified": True,
            },
        ]
        if mode == "practice"
        else []
    )


def test_lesson_generation_rejects_practice_only_assessment_stage():
    provider = FakeProvider(make_draft())
    documents = FakeDocumentService()
    with make_client(provider, documents) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request("explain", assessment_stage="practice"),
        )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "assessment_stage"]
    assert response.json()["detail"][0]["type"] == "extra_forbidden"
    assert provider.calls == []
    assert documents.calls == []


def test_practice_assessment_rejects_unknown_assessment_stage():
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    with make_client(provider, documents) as client:
        response = client.post(
            "/teaching/assessments",
            json=valid_request("practice", assessment_stage="immediate"),
        )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "assessment_stage"]
    assert provider.calls == []


def test_numeric_example_request_expands_retrieval_before_grounded_validation():
    example_chunk = f"{'b' * 32}:000001"
    initial = [
        make_source(chunk_id=f"{'c' * 32}:000001", text="This passage mentions 15 but not the other operand."),
        make_source(chunk_id=f"{'d' * 32}:000002", text="This passage mentions 16 but not the other operand."),
    ]
    example = make_source(
        chunk_id=example_chunk,
        text="Distributive multiplication example: 16 Ã— 15 = 16 Ã— (10 + 5) = 160 + 80 = 240.",
    )

    class ExpandedDocumentService(FakeDocumentService):
        def retrieve(self, *, question, document_id=None, top_k=5):
            self.calls.append((question, document_id, top_k))
            if question == "source example 16 times 15 distributive method":
                passages = [example]
            elif question.startswith("source example"):
                passages = initial
            else:
                passages = initial
            return DocumentRetrievalResponse(
                question=question,
                document_filter=document_id,
                retrieval_method=self.retrieval_method,
                passages=passages,
            )

    draft = make_draft(
        citations=[example_chunk],
        content={
            "key_idea": "Split a factor into place-value parts.",
            "explanation": "Calculate partial products and add them.",
            "steps": ["Split 15 into 10 and 5.", "Multiply each part by 16.", "Add 160 and 80."],
            "worked_example": "16 Ã— 15 = 160 + 80 = 240",
            "common_mistake": None,
        },
    )
    documents = ExpandedDocumentService()
    with make_client(FakeProvider(draft), documents) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request(
                "explain",
                question="Explain the distributive method for multiplying by 15 using 16 Ã— 15, and explain why splitting 15 into 10 and 5 works.",
            ),
        )
    assert response.status_code == 200, response.text
    assert len(documents.calls) == 2
    assert documents.calls[1][0] == "source example 16 times 15 distributive method"
    assert response.json()["sources"][0]["chunk_id"] == example_chunk


def test_requested_operands_ignore_extra_numbers_in_explanation_text():
    question = (
        "Create practice multiplying by 15 using 16 times 15, "
        "and explain why splitting 15 into 10 and 5 works."
    )

    assert _requested_numeric_operands(question) == ["16", "15"]


def test_conceptual_math_assessment_uses_source_grounded_qwen_path(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "practice.sqlite3")
    with make_client(provider, documents) as client:
        response = client.post(
            "/teaching/assessments",
            json=valid_request(
                "practice",
                question="Create a practice test about what the source says about the multiplication shortcut.",
                practice_question_count=1,
            ),
        )
    assert response.status_code == 201, response.text
    assert provider.calls


def test_invalid_qwen_conceptual_math_assessment_uses_disclosed_source_matched_fallback(tmp_path):
    provider = FakeProvider("not valid JSON")
    source = make_source(text="16\ufffd15 Answer: 240. 16\ufffd(10+5)=160+80.")
    documents = FakeDocumentService(passages=[source])
    documents.repository = SimpleNamespace(database_path=tmp_path / "fallback.sqlite3")
    request = valid_request(
        "practice",
        concept_id="multiplication_by_15",
        question="Create practice about multiplying by 15 using 16 times 15 and why splitting 15 into 10 and 5 works.",
        assessment_stage="practice",
        practice_question_count=3,
    )

    with make_client(provider, documents) as client:
        response = client.post("/teaching/assessments", json=request)

    assert response.status_code == 201, response.text
    assessment = response.json()
    assert len(assessment["questions"]) == 3
    assert all(question["question_type"] == "practice" for question in assessment["questions"])
    assert all("answer" not in question and "explanation" not in question for question in assessment["questions"])
    assert all("page 7" in question["source_references"][0] for question in assessment["questions"])
    assert "generated in Python" in assessment["evaluation_note"]
    assert len(provider.calls) == 2


def test_invalid_qwen_fallback_uses_indexed_x_query_for_replacement_glyph_example(tmp_path):
    source = make_source(
        chunk_id=f"{'e' * 32}:000024",
        text="Worked example: 16\ufffd15 Answer: 240. 16\ufffd(10+5)=160+80.",
    ).model_copy(update={"page_number": 12})
    unrelated = make_source(
        chunk_id=f"{'f' * 32}:000033",
        text="Squares include (a+b)^2=a^2+2ab+b^2.",
    ).model_copy(update={"page_number": 17})

    class RankedFallbackDocumentService(FakeDocumentService):
        def retrieve(self, *, question, document_id=None, top_k=5):
            self.calls.append((question, document_id, top_k))
            passages = [source] if question.strip() == "16 x 15" else [unrelated]
            return DocumentRetrievalResponse(
                question=question,
                document_filter=document_id,
                retrieval_method=self.retrieval_method,
                passages=passages,
            )

    documents = RankedFallbackDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "fallback-x-query.sqlite3")
    provider = FakeProvider("not valid JSON")
    request = valid_request(
        "practice",
        concept_id="multiplication_by_15",
        question=(
            "Create practice about multiplying by 15 using 16 times 15 and why "
            "splitting 15 into 10 and 5 works."
        ),
        assessment_stage="practice",
        practice_question_count=3,
    )

    with make_client(provider, documents) as client:
        response = client.post("/teaching/assessments", json=request)

    assert response.status_code == 201, response.text
    assessment = response.json()
    assert len(assessment["questions"]) == 3
    assert all(
        question["source_references"] == ["Matiks_Notes.pdf Â· page 12"]
        for question in assessment["questions"]
    )
    assert any(call[0] == "16 x 15" for call in documents.calls)
    assert "generated in Python" in assessment["evaluation_note"]


def test_ungrounded_generated_calculation_uses_only_the_matching_source_example():
    source = make_source(
        text="Distributive example: 16x15 Answer: 240. 16 x (10 + 5) = 160 + 80."
    )
    draft = TeachingService._parse_draft(json.dumps(make_draft(content={
        "key_idea": "Split into place-value parts.",
        "explanation": "The partial products can be added.",
        "steps": ["Split 15 into 10 and 5."],
        "worked_example": "16 Ã— 15 = 100 + 110 + 30 = 240",
        "common_mistake": None,
    })), "explain")
    grounded = TeachingService._ground_explain_example(
        draft,
        [source],
        question="Explain multiplication using 16 Ã— 15.",
    )
    assert "240" in grounded.content.worked_example
    assert "110" not in grounded.content.worked_example
    assert grounded.content.worked_example.startswith("16")


def test_retrieved_pdf_example_with_replacement_multiplication_glyph_is_recognized():
    source = make_source(
        text=(
            "02. [EASY] 16 \ufffd 15 Answer: 240. "
            "16\ufffd(10+5)=160+80. 03. [MEDIUM] 23 \ufffd 17 Answer: 391."
        )
    )
    draft = TeachingService._parse_draft(json.dumps(make_draft(content={
        "key_idea": "Split a factor into parts.",
        "explanation": "Multiply by each part and combine the partial products.",
        "steps": ["Split 15 into 10 and 5."],
        "worked_example": "16 x 15 = 100 + 110 + 30 = 240",
        "common_mistake": None,
    })), "explain")

    grounded = TeachingService._ground_explain_example(
        draft,
        [source],
        question="Explain why the source example 16 times 15 works.",
    )

    assert grounded.content.worked_example.startswith("16")
    assert "240" in grounded.content.worked_example
    assert "110" not in grounded.content.worked_example
    assert "160+80" in grounded.content.worked_example


def test_unrelated_passage_with_same_numbers_is_not_used_as_matching_example():
    source = make_source(
        text="02. [EASY] 15^2 Answer: 225. 03. [MEDIUM] 26^2 Answer: 676. (30-4)^2=900-240+16=676."
    )
    draft = TeachingService._parse_draft(json.dumps(make_draft(content={
        "key_idea": "Split into parts.",
        "explanation": "Multiply each part and combine the results.",
        "steps": ["Split 15 into 10 and 5."],
        "worked_example": "16 x 15 = 100 + 110 + 30 = 240",
        "common_mistake": None,
    })), "explain")

    with pytest.raises(InvalidOllamaResponseError, match="worked example was not grounded"):
        TeachingService._ground_explain_example(
            draft,
            [source],
            question="Explain multiplication by 15 using 16 times 15.",
        )


def test_practice_question_cannot_use_unrelated_citation_with_matching_number_tokens(caplog):
    source = make_source(
        text="Squaring uses multiplication. 15^2 Answer: 225. 26^2 Answer: 676. (30-4)^2=900-240+16=676."
    )
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question(
        question="Why does splitting 15 into 10 and 5 work for multiplying 16 by 15?",
        expression="16 * 15",
        answer="240",
    )]))
    documents = FakeDocumentService(passages=[source])

    with make_client(provider, documents) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request(
                "practice",
                question="Create practice about multiplying by 15 using the example 16 times 15.",
                practice_question_count=1,
            ),
        )

    assert response.status_code == 502
    assert "not contain the requested numerical example" in caplog.text


def test_recommendation_is_optional_and_passed_to_prompt_when_present():
    recommendation = {
        "student_id": "student-17",
        "concept_id": "multiplication_by_9",
        "mastery_score": 0.3,
        "mastery_percentage": 30.0,
        "intervention_category": "FOUNDATIONAL_SUPPORT",
        "recommended_action": "Use a simple explanation and worked example.",
        "recommendation_reason": "Mastery is currently low.",
        "suggested_activity": "Try a guided question.",
        "next_step": "Reassess after practice.",
    }
    provider = FakeProvider(make_draft())
    with make_client(provider, FakeDocumentService()) as client:
        without = client.post("/teaching/generate", json=valid_request("ask"))
        with_recommendation = client.post(
            "/teaching/generate",
            json=valid_request("ask", recommendation=recommendation),
        )
    assert without.status_code == 200
    assert without.json()["intervention_category"] is None
    assert with_recommendation.status_code == 200
    assert with_recommendation.json()["intervention_category"] == "FOUNDATIONAL_SUPPORT"
    assert "FOUNDATIONAL_SUPPORT" in provider.calls[-1][1]


def test_no_context_returns_insufficiency_without_calling_ollama():
    provider = FakeProvider()
    documents = FakeDocumentService(passages=[])
    with make_client(provider, documents) as client:
        response = client.post("/teaching/generate", json=valid_request("ask"))

    assert response.status_code == 200
    assert response.json()["insufficient_context"] is True
    assert response.json()["sources"] == []
    assert response.json()["citations"] == []
    assert "couldn't find relevant material" in response.json()["content"]["explanation"]
    assert response.json()["generation_mode"] == "not_generated"
    assert provider.calls == []


def test_citations_not_in_retrieved_passages_are_rejected():
    provider = FakeProvider(make_draft(citations=["forged:000001"]))
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post("/teaching/generate", json=valid_request("ask"))
    assert response.status_code == 502
    assert "invalid or unverifiable" in response.json()["detail"]
    assert "citation did not match a retrieved source chunk" in response.json()["detail"]


def test_model_cannot_insert_unverified_page_or_document_references():
    content = make_draft()["content"]
    content["explanation"] = "The shortcut is described on page 999."
    provider = FakeProvider(make_draft(content=content))
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post("/teaching/generate", json=valid_request())
    assert response.status_code == 502


def test_explain_example_uses_source_formula_instead_of_unsupported_numbers():
    source = make_source()
    source.text = "Multiply by 9: nÃ—9 = nÃ—10 - n."
    content = make_draft()["content"]
    content["worked_example"] = "For 123 Ã— 9, calculate 1230 - 123 = 1107."
    content["common_mistake"] = "Forgetting to subtract the number."
    draft = TeachingDraft.model_validate(make_draft(content=content))

    result = TeachingService._ground_explain_example(draft, [source])

    assert result.content.worked_example == "nÃ—9 = nÃ—10 - n"
    assert result.content.common_mistake is None


def test_ask_rejects_numeric_claims_not_present_in_source():
    content = make_draft()["content"]
    content["explanation"] = "For example, 1230 minus 123 gives the answer."
    provider = FakeProvider(make_draft(content=content))
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post("/teaching/generate", json=valid_request("ask"))
    assert response.status_code == 502


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (OllamaUnavailableError(), 503),
        (OllamaTimeoutError(), 504),
    ],
)
def test_ollama_failures_map_to_safe_http_errors(error, expected_status):
    provider = FakeProvider(error=error)
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post("/teaching/generate", json=valid_request("ask"))
    assert response.status_code == expected_status
    assert "Traceback" not in response.text


def test_malformed_json_and_unverifiable_output_return_502():
    provider = FakeProvider("{not-json")
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post("/teaching/generate", json=valid_request("ask"))
    assert response.status_code == 502


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('whoami')",
        "2 ** 100",
        "8 // 2",
        "1 / 0",
        "1e999",
    ],
)
def test_restricted_arithmetic_rejects_unsafe_or_unsupported_expressions(expression):
    with pytest.raises(ArithmeticValidationError):
        evaluate_arithmetic(expression)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("37 * 9", "333"),
        ("(10 - 1) * 7", "63"),
        ("7 / 2", "7/2"),
        ("-4 + 10", "6"),
    ],
)
def test_restricted_arithmetic_computes_exact_results(expression, expected):
    from src.teaching.arithmetic import format_fraction

    assert format_fraction(evaluate_arithmetic(expression)) == expected


def test_numerical_practice_recomputes_answer_and_rejects_bad_drafts():
    incorrect_model_answer = make_draft(
        practice_questions=[make_practice_question(answer="334")]
    )
    provider = FakeProvider(incorrect_model_answer)
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request("practice", practice_question_count=1),
        )
    assert response.status_code == 200
    assert response.json()["practice_questions"][0]["answer"] == "333"
    assert response.json()["practice_questions"][0]["answer_verified"] is True

    invalid_expression = make_draft(
        practice_questions=[
            make_practice_question(expression="__import__('os').system('whoami')")
        ]
    )
    provider = FakeProvider(invalid_expression)
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request("practice", practice_question_count=1),
        )
    assert response.status_code == 502
    assert "after one correction" in response.json()["detail"]
    assert len(provider.calls) == 2
    assert "__import__" not in response.text



def test_quoted_null_arithmetic_and_numeric_source_fact_are_verified_as_facts():
    question = {
        "question": "What is the time limit for the Mental Math Sprint?",
        "arithmetic_expression": "null",
        "answer": "60",
        "explanation": "The Sprint time limit is listed as 60 seconds.",
        "citations": [CHUNK_ID],
        "question_type": "numeric",
    }
    provider = FakeProvider(make_draft(practice_questions=[question]))
    documents = FakeDocumentService(
        [make_source(text="The Mental Math Sprint time limit is 60 seconds.")]
    )
    with make_client(provider, documents) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request("practice", practice_question_count=1),
        )
    assert response.status_code == 200, response.text
    generated = response.json()["practice_questions"][0]
    assert generated["arithmetic_expression"] is None
    assert generated["answer"] == "60"
    assert generated["answer_verified"] is True


def test_multiple_choice_requires_distinct_options_and_matching_answer():
    question = make_practice_question(expression=None, answer="Multiply by ten, then subtract the number.")
    question.update({
        "question_type": "multiple_choice",
        "options": [
            "Multiply by ten, then subtract the number.",
            "Multiply by ten, then subtract the number.",
            "Add ten to the number.",
        ],
    })
    provider = FakeProvider(make_draft(practice_questions=[question]))
    with make_client(provider, FakeDocumentService()) as client:
        response = client.post(
            "/teaching/generate",
            json=valid_request("practice", practice_question_count=1),
        )
    assert response.status_code == 502
    assert len(provider.calls) == 2

def test_practice_assessment_hides_solutions_and_scores_submitted_answers(tmp_path):
    questions = [make_practice_question(), make_practice_question(expression="18 * 9", answer="162")]
    provider = FakeProvider(make_draft(practice_questions=questions))
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "practice.sqlite3")
    with make_client(provider, documents) as client:
        created = client.post("/teaching/assessments", json=valid_request("practice"))

        assert created.status_code == 201
        assessment = created.json()
        assert len(assessment["questions"]) == 2
        assert all("answer" not in question and "explanation" not in question for question in assessment["questions"])
        response = client.post(
            f"/teaching/assessments/{assessment['assessment_id']}/submit",
            json={
                "student_id": "student-17",
                "answers": [
                    {"question_id": assessment["questions"][0]["question_id"], "answer": "333"},
                    {"question_id": assessment["questions"][1]["question_id"], "answer": "18*9"},
                ],
            },
        )

    assert response.status_code == 200
    result = response.json()
    assert result["correct_count"] == 2
    assert result["question_count"] == 2
    assert result["score_percentage"] == 100
    assert [item["correct"] for item in result["questions"]] == [True, True]
    assert all(item["correct_answer"] for item in result["questions"])


def test_progressive_hints_confidence_and_independent_retry_create_verified_evidence(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "practice.sqlite3")
    events = EventRepository(tmp_path / "learner_events.sqlite3")
    with make_client(provider, documents) as client:
        created = client.post(
            "/teaching/assessments",
            json=valid_request("practice", concept_id="artificial_neuron", practice_question_count=1),
        )
        assert created.status_code == 201, created.text
        assessment = created.json()
        question = assessment["questions"][0]
        assert question["question_type"] == "practice"
        assert question["hints_available"] == 3
        question_path = f"/teaching/assessments/{assessment['assessment_id']}/questions/{question['question_id']}"
        assert client.post(f"{question_path}/start", json={"student_id": "student-17"}).status_code == 200

        hints = [
            client.post(f"{question_path}/hints", json={"student_id": "student-17"})
            for _ in range(3)
        ]
        assert [response.json()["hint_level"] for response in hints] == [1, 2, 3]
        assert all(response.status_code == 200 for response in hints)
        assert client.post(f"{question_path}/hints", json={"student_id": "student-17"}).status_code == 409

        wrong = client.post(
            f"{question_path}/attempts",
            json={"student_id": "student-17", "answer": "0", "confidence": 90},
        )
        assert wrong.status_code == 200, wrong.text
        assert wrong.json()["correct"] is False
        assert wrong.json()["retry_available"] is True
        assert wrong.json()["answer_revealed"] is False
        assert wrong.json()["correct_answer"] is None

        retry = client.post(
            f"{question_path}/attempts",
            json={"student_id": "student-17", "answer": "333", "confidence": 65},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["correct"] is True
        assert retry.json()["independent_attempt"] is True
        assert retry.json()["answer_revealed"] is True
        assert retry.json()["correct_answer"] == "333"
        assert retry.json()["assessment_completed"] is True
        duplicate = client.post(
            f"{question_path}/attempts",
            json={"student_id": "student-17", "answer": "333", "confidence": 65},
        )
        assert duplicate.status_code == 409

    verified = events.get_verified_for_student("student-17", concept_id="artificial_neuron")
    feature_data = extract_learner_features(
        verified,
        student_id="student-17",
        concept_id="artificial_neuron",
    )
    assert feature_data["features"]["practice_accuracy"] == 0.0
    assert feature_data["features"]["avg_confidence"] == 0.9
    assert feature_data["features"]["independent_attempt_rate"] == 0.0
    assert feature_data["features"]["hint_usage_rate"] == 1.0
    assert feature_data["features"]["independent_retry_success"] == 1.0
    assert feature_data["features"]["retry_observation_available"] == 1.0
    assert all(event.response_text is None for event in verified)


def test_diagnostic_stage_is_recorded_as_baseline_evidence(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    database_path = tmp_path / "practice.sqlite3"
    documents.repository = SimpleNamespace(database_path=database_path)
    with make_client(provider, documents) as client:
        created = client.post(
            "/teaching/assessments",
            json=valid_request("practice", assessment_stage="diagnostic", practice_question_count=1),
        )
        assert created.status_code == 201, created.text
        question = created.json()["questions"][0]
        assert question["question_type"] == "diagnostic"
        assert question["learning_stage"] == "baseline_before_teaching"
        path = f"/teaching/assessments/{created.json()['assessment_id']}/questions/{question['question_id']}"
        assert client.post(f"{path}/start", json={"student_id": "student-17"}).status_code == 200
        assert client.post(f"{path}/hints", json={"student_id": "student-17"}).status_code == 409
        answer = client.post(
            f"{path}/attempts",
            json={"student_id": "student-17", "answer": "0", "confidence": 75},
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["answer_revealed"] is True
        assert answer.json()["retry_available"] is False
        assert client.post(
            f"{path}/attempts",
            json={"student_id": "student-17", "answer": "333", "confidence": 80},
        ).status_code == 409
    stored = EventRepository(tmp_path / "learner_events.sqlite3").get_verified_for_student(
        "student-17", concept_id="multiplication_by_9"
    )
    diagnostic = [event for event in stored if event.event_type == "answer_submitted"]
    assert len(diagnostic) == 1
    assert diagnostic[0].question_type == "diagnostic"
    assert diagnostic[0].confidence == 75


def test_delayed_recall_requires_prior_completed_assessment_and_records_target_only_event(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    database_path = tmp_path / "practice.sqlite3"
    documents.repository = SimpleNamespace(database_path=database_path)
    with make_client(provider, documents) as client:
        created = client.post(
            "/teaching/assessments",
            json=valid_request("practice", practice_question_count=1),
        ).json()
        question = created["questions"][0]
        submitted = client.post(
            f"/teaching/assessments/{created['assessment_id']}/submit",
            json={"student_id": "student-17", "answers": [{"question_id": question["question_id"], "answer": "333"}]},
        )
        assert submitted.status_code == 200
        too_soon = client.post(
            "/teaching/assessments",
            json=valid_request("practice", assessment_stage="delayed", practice_question_count=1),
        )
        assert too_soon.status_code == 409
        with sqlite3.connect(database_path) as connection:
            old_completion = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
            connection.execute(
                "UPDATE practice_assessments SET submitted_at = ? WHERE assessment_id = ?",
                (old_completion, created["assessment_id"]),
            )
        delayed = client.post(
            "/teaching/assessments",
            json=valid_request("practice", assessment_stage="delayed", practice_question_count=1),
        )
    assert delayed.status_code == 201, delayed.text
    delayed_question = delayed.json()["questions"][0]
    assert delayed_question["question_type"] == "delayed"
    assert delayed_question["learning_stage"] == "delayed_recall"


def test_explain_back_stores_only_grounded_score_and_feedback(tmp_path):
    provider = FakeProvider({"evaluation_score": 0.8, "feedback": "You connected the shortcut to place value."})
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "practice.sqlite3")
    response_text = "Multiplying by nine is close to multiplying by ten. I subtract one group to correct it."
    with make_client(provider, documents) as client:
        response = client.post(
            "/teaching/explain-back",
            json={
                "student_id": "student-17",
                "concept_id": "multiplication_by_9",
                "question": "Why does the multiplication shortcut work?",
                "document_id": DOCUMENT_ID,
                "response_text": response_text,
            },
        )
    assert response.status_code == 200, response.text
    assert response.json()["evaluation_score"] == 0.8
    events = EventRepository(tmp_path / "learner_events.sqlite3").get_verified_for_student("student-17")
    assert len(events) == 1
    assert events[0].event_type == "explanation_submitted"
    assert events[0].evaluation_score == 0.8
    assert events[0].response_text is None


def test_multiple_choice_assessment_keeps_key_hidden_until_backend_grading(tmp_path):
    choice = {
        "question": "Which statement matches the retrieved passage?",
        "arithmetic_expression": None,
        "answer": "Multiply by ten, then subtract the number.",
        "explanation": "The passage describes the multiply by nine shortcut.",
        "citations": [CHUNK_ID],
        "question_type": "multiple_choice",
        "options": [
            "Multiply by ten, then subtract the number.",
            "Divide by ten, then add the number.",
            "Square the number.",
        ],
    }
    provider = FakeProvider(make_draft(practice_questions=[choice]))
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "choice.sqlite3")
    with make_client(provider, documents) as client:
        created = client.post("/teaching/assessments", json=valid_request("practice", practice_question_count=1))
        assert created.status_code == 201
        question = created.json()["questions"][0]
        assert question["answer_kind"] == "multiple_choice"
        assert len(question["options"]) == 3
        assert "answer" not in question
        result = client.post(
            f"/teaching/assessments/{created.json()['assessment_id']}/submit",
            json={"student_id": "student-17", "answers": [{"question_id": question["question_id"], "answer": question["options"][0]}]},
        )
    assert result.status_code == 200
    assert result.json()["questions"][0]["correct"] is True
    assert result.json()["questions"][0]["correct_answer"] == choice["answer"]


def test_practice_assessment_rejects_wrong_owner_and_duplicate_submission(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "practice.sqlite3")
    with make_client(provider, documents) as client:
        created = client.post(
            "/teaching/assessments",
            json=valid_request("practice", practice_question_count=1),
        ).json()
        assessment_id = created["assessment_id"]
        question_id = created["questions"][0]["question_id"]
        answers = {"student_id": "student-17", "answers": [{"question_id": question_id, "answer": "333"}]}
        wrong_owner = client.post(
            f"/teaching/assessments/{assessment_id}/submit",
            json={**answers, "student_id": "another-student"},
        )
        submitted = client.post(f"/teaching/assessments/{assessment_id}/submit", json=answers)
        duplicate = client.post(f"/teaching/assessments/{assessment_id}/submit", json=answers)

    assert wrong_owner.status_code == 404
    assert submitted.status_code == 200
    assert duplicate.status_code == 409


def test_assessment_submission_requires_every_server_issued_question(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question(), make_practice_question()]))
    documents = FakeDocumentService()
    documents.repository = SimpleNamespace(database_path=tmp_path / "practice.sqlite3")
    with make_client(provider, documents) as client:
        created = client.post("/teaching/assessments", json=valid_request("practice")).json()
        response = client.post(
            f"/teaching/assessments/{created['assessment_id']}/submit",
            json={
                "student_id": "student-17",
                "answers": [{"question_id": created["questions"][0]["question_id"], "answer": "333"}],
            },
        )
    assert response.status_code == 422


def test_practice_score_uses_submitted_answers_and_does_not_persist_answer_text(tmp_path):
    provider = FakeProvider(make_draft(practice_questions=[make_practice_question()]))
    documents = FakeDocumentService()
    database_path = tmp_path / "practice.sqlite3"
    documents.repository = SimpleNamespace(database_path=database_path)
    with make_client(provider, documents) as client:
        created = client.post(
            "/teaching/assessments",
            json=valid_request("practice", practice_question_count=1),
        ).json()
        question_id = created["questions"][0]["question_id"]
        response = client.post(
            f"/teaching/assessments/{created['assessment_id']}/submit",
            json={"student_id": "student-17", "answers": [{"question_id": question_id, "answer": "334"}]},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["correct_count"] == 0
    assert result["score_percentage"] == 0
    assert result["questions"][0]["submitted_answer"] == "334"
    import sqlite3
    with sqlite3.connect(database_path) as connection:
        persisted = connection.execute("SELECT results_json FROM practice_assessments").fetchone()[0]
    assert "334" not in persisted
    assert result["questions"][0]["source_references"] == ["Matiks_Notes.pdf Â· page 7"]


def test_invalid_request_and_mismatched_recommendation_are_rejected():
    with make_client(FakeProvider(), FakeDocumentService()) as client:
        assert client.post(
            "/teaching/generate",
            json=valid_request(mode="unknown"),
        ).status_code == 422
        assert client.post(
            "/teaching/generate",
            json=valid_request("ask", question=" "),
        ).status_code == 422
        assert client.post(
            "/teaching/generate",
            json=valid_request("ask", top_k=11),
        ).status_code == 422
        recommendation = {
            "student_id": "different",
            "concept_id": "multiplication_by_9",
            "mastery_score": 0.3,
            "mastery_percentage": 30.0,
            "intervention_category": "FOUNDATIONAL_SUPPORT",
            "recommended_action": "Explain.",
            "recommendation_reason": "Reason.",
            "suggested_activity": "Practice.",
            "next_step": "Continue.",
        }
        assert client.post(
            "/teaching/generate",
            json=valid_request("ask", recommendation=recommendation),
        ).status_code == 422


def test_teaching_route_is_registered_on_existing_application():
    assert "/teaching/generate" in main_app.openapi()["paths"]


def test_application_startup_does_not_initialize_ollama_http_client():
    with TestClient(main_app):
        assert main_app.state.teaching_provider._client is None


def test_ollama_provider_posts_non_streaming_json_and_is_lazy():
    requests = []
    expected = '{"reply":"ready"}'

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"model": "qwen3:4b", "response": expected, "done": True},
        )

    client = httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(handler),
    )
    provider = OllamaProvider(
        OllamaSettings(),
        client=client,
    )
    assert provider._client is client
    result = asyncio.run(provider.generate(system="system", prompt="prompt"))
    asyncio.run(client.aclose())

    assert result == expected
    assert requests[0]["model"] == "qwen3:4b"
    assert requests[0]["stream"] is False
    assert requests[0]["format"] == "json"
    assert requests[0]["options"] == {
        "temperature": 0.2,
        "top_p": 0.9,
        "num_predict": 2048,
    }


@pytest.mark.parametrize(
    ("failure", "expected_error"),
    [
        ("connection", OllamaUnavailableError),
        ("timeout", OllamaTimeoutError),
        ("malformed_json", InvalidOllamaResponseError),
        ("incomplete", InvalidOllamaResponseError),
        ("token_limit", InvalidOllamaResponseError),
    ],
)
def test_ollama_provider_classifies_transport_and_response_failures(failure, expected_error):
    def handler(request):
        if failure == "connection":
            raise httpx.ConnectError("offline", request=request)
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if failure == "malformed_json":
            return httpx.Response(200, text="not-json")
        if failure == "token_limit":
            return httpx.Response(
                200,
                json={
                    "response": '{"content":',
                    "done": True,
                    "done_reason": "length",
                    "eval_count": 1024,
                },
            )
        return httpx.Response(200, json={"response": "answer", "done": False})

    client = httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(handler),
    )
    provider = OllamaProvider(OllamaSettings(), client=client)

    async def invoke():
        try:
            await provider.generate(system="system", prompt="prompt")
        finally:
            await client.aclose()

    with pytest.raises(expected_error):
        asyncio.run(invoke())


def test_provider_constructor_does_not_create_a_connection():
    assert OllamaProvider()._client is None


def test_ollama_configuration_rejects_non_local_hosts(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://example.com")
    with pytest.raises(ValueError, match="local HTTP loopback"):
        OllamaSettings.from_environment()


def test_assessment_eligibility_reports_delayed_unlock_and_numeric_answer_kind(tmp_path):
    source = make_source(text="Multiplication finds the product of equal groups.")
    documents = FakeDocumentService(passages=[source])
    database_path = tmp_path / "eligibility.sqlite3"
    documents.repository = SimpleNamespace(database_path=database_path)
    provider = FakeProvider(make_draft())

    with make_client(provider, documents) as client:
        initial = client.get(
            "/teaching/assessments/eligibility",
            params={"student_id": "student-17", "concept_id": "multiplication_by_nine"},
        )
        assert initial.status_code == 200
        assert initial.json()["delayed_available"] is False
        assert initial.json()["prior_practice_count"] == 0

        created = client.post(
            "/teaching/assessments",
            json=valid_request(
                "practice",
                concept_id="multiplication_by_nine",
                question="Practice multiplication",
                practice_question_count=5,
            ),
        )
        assert created.status_code == 201, created.text
        assessment = created.json()
        assert len(assessment["questions"]) == 5
        assert all(q["answer_kind"] == "calculation" and q["options"] == [] for q in assessment["questions"])
        assert assessment["generation_mode"] == "deterministic_python"

        for q in assessment["questions"]:
            res = client.post(
                f"/teaching/assessments/{assessment['assessment_id']}/questions/{q['question_id']}/attempts",
                json={"student_id": "student-17", "answer": "0", "confidence": 50},
            )
            assert res.status_code == 200
            if res.json()["retry_available"]:
                res2 = client.post(
                    f"/teaching/assessments/{assessment['assessment_id']}/questions/{q['question_id']}/attempts",
                    json={"student_id": "student-17", "answer": "0", "confidence": 50},
                )
                assert res2.status_code == 200

        after_practice = client.get(
            "/teaching/assessments/eligibility",
            params={"student_id": "student-17", "concept_id": "multiplication_by_nine"},
        )
        assert after_practice.status_code == 200
        assert after_practice.json()["delayed_available"] is False
        assert after_practice.json()["prior_practice_count"] == 1
        assert after_practice.json()["delayed_hours_remaining"] > 23.0

        with sqlite3.connect(database_path) as connection:
            old_completion = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
            connection.execute(
                "UPDATE practice_assessments SET submitted_at = ? WHERE assessment_id = ?",
                (old_completion, assessment["assessment_id"]),
            )

        ready = client.get(
            "/teaching/assessments/eligibility",
            params={"student_id": "student-17", "concept_id": "multiplication_by_nine"},
        )
        assert ready.status_code == 200
        assert ready.json()["delayed_available"] is True
