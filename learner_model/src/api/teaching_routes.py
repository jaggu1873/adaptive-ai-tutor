"""Document-grounded teaching endpoint backed by the local Ollama service."""

from __future__ import annotations

import logging
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool
from typing_extensions import Annotated as TypedAnnotated

from src.api.document_routes import get_document_service
from src.documents.service import DocumentNotFoundError, DocumentService
from src.events.repository import event_repository_for_documents
from src.events.schemas import LearnerInteractionEvent
from src.teaching.provider import (
    InvalidOllamaResponseError,
    OllamaProvider,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from src.teaching.assessments import (
    AssessmentAlreadySubmittedError,
    AssessmentNotFoundError,
    AssessmentQuestionCompleteError,
    AssessmentQuestionNotFoundError,
    DelayedRecallNotReadyError,
    HintLimitExceededError,
    PracticeAttemptResult,
    PracticeAttemptSubmission,
    PracticeAssessmentRepository,
    PracticeAssessmentResponse,
    PracticeEligibilityResponse,
    PracticeHintResponse,
    PracticeQuestionStartRequest,
    PracticeSubmission,
    PracticeSubmissionResult,
)
from src.teaching.math_generator import (
    UnsupportedMathSourceError,
    detect_math_skill,
    generate_math_questions,
)
from src.teaching.schemas import (
    PracticeAssessmentRequest,
    TeachingContent,
    TeachingRequest,
    TeachingResponse,
    TeachingSource,
)
from src.teaching.service import (
    TeachingService,
    _contains_requested_numeric_example,
    _requested_numeric_operands,
)


router = APIRouter(prefix="/teaching", tags=["Document-grounded teaching"])
logger = logging.getLogger(__name__)


class ExplainBackSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: TypedAnnotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    concept_id: TypedAnnotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    question: TypedAnnotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    document_id: TypedAnnotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    response_text: TypedAnnotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]


class ExplainBackResult(BaseModel):
    evaluation_score: float = Field(ge=0, le=1)
    feedback: str = Field(min_length=1, max_length=1000)


def _assessment_repository(documents: DocumentService) -> PracticeAssessmentRepository:
    return PracticeAssessmentRepository(
        documents.repository.database_path,
        event_repository=event_repository_for_documents(documents.repository.database_path),
    )


async def _generate_practice(
    payload: PracticeAssessmentRequest,
    *,
    documents: DocumentService,
    provider: OllamaProvider,
) -> TeachingResponse:
    skill = detect_math_skill(payload.question)
    conceptual_intent = re.search(
        r"\b(?:why|how\s+does|explain|concept|meaning|reason|describe|compare|source\s+(?:says?|states?|teaches?)|in\s+your\s+own\s+words)\b",
        payload.question,
        re.IGNORECASE,
    )
    fallback_error: InvalidOllamaResponseError | None = None
    if skill is None:
        return await TeachingService(provider).generate(payload, documents=documents)
    if conceptual_intent:
        try:
            return await TeachingService(provider).generate(payload, documents=documents)
        except InvalidOllamaResponseError as error:
            # Keep conceptual generation source-validated. If it fails and the
            # same source contains the requested arithmetic example, switch to
            # Python-verified math questions and disclose the fallback.
            fallback_error = error
            logger.warning(
                "Source-grounded conceptual practice failed validation; checking for a "
                "source-matched deterministic %s fallback (%s)",
                skill,
                error.reason,
            )

    retrieval = await run_in_threadpool(
        documents.retrieve,
        question=payload.question,
        document_id=payload.document_id,
        top_k=payload.top_k,
    )
    if not retrieval.passages:
        if fallback_error is not None:
            raise fallback_error
        return await TeachingService(provider).generate(payload, documents=documents)
    numerical_passages = retrieval.passages
    if fallback_error is not None:
        operands = _requested_numeric_operands(payload.question)
        allow_reversed = skill == "multiplication"
        matched_passages = [
            passage for passage in numerical_passages
            if _contains_requested_numeric_example(
                passage.text,
                operands,
                allow_reversed=allow_reversed,
            )
        ] if len(operands) == 2 else []
        logger.info(
            "Practice fallback source validation stage=initial operands=%s retrieved=%s matched=%s",
            operands,
            [(passage.chunk_id, passage.page_number) for passage in numerical_passages],
            [(passage.chunk_id, passage.page_number) for passage in matched_passages],
        )
        matched = bool(matched_passages)
        if matched_passages:
            logger.warning(
                "Practice fallback source-grounding validated at initial retrieval: operands=%s passages=%s",
                operands,
                [(passage.chunk_id, passage.page_number) for passage in matched_passages],
            )
        if len(operands) == 2 and not matched:
            operation = "distributive method" if "distribut" in payload.question.casefold() else "arithmetic example"
            orders = [operands]
            if skill == "multiplication":
                orders.append(list(reversed(operands)))
            searched_results: list[tuple[str, list[tuple[str, int]]]] = []
            for first, second in orders:
                for query in (
                    f"source example {first} times {second} {operation}",
                    f"source example {first} x {second} {operation}",
                    f"{first} x {second}",
                ):
                    expanded = await run_in_threadpool(
                        documents.retrieve,
                        question=query,
                        document_id=payload.document_id,
                        top_k=payload.top_k,
                    )
                    matching = [
                        passage for passage in expanded.passages
                        if _contains_requested_numeric_example(
                            passage.text,
                            operands,
                            allow_reversed=allow_reversed,
                        )
                    ]
                    searched_results.append((
                        query,
                        [(passage.chunk_id, passage.page_number) for passage in expanded.passages],
                    ))
                    logger.info(
                        "Practice fallback source validation stage=expanded query=%r retrieved=%s matched=%s",
                        query,
                        [(passage.chunk_id, passage.page_number) for passage in expanded.passages],
                        [(passage.chunk_id, passage.page_number) for passage in matching],
                    )
                    if matching:
                        logger.warning(
                            "Practice fallback source-grounding validated: query=%r operands=%s passages=%s",
                            query,
                            operands,
                            [(passage.chunk_id, passage.page_number) for passage in matching],
                        )
                        numerical_passages = matching
                        matched = True
                        break
                if matched:
                    break
            if not matched:
                logger.warning(
                    "Practice fallback rejected at source-grounding validation: no retrieved passage "
                    "contained requested operands %s after retrieval queries and results %s",
                    operands,
                    searched_results,
                )
                raise fallback_error
    numerical = generate_math_questions(
        topic=payload.question,
        passages=numerical_passages,
        count=payload.practice_question_count,
    )
    assert numerical is not None
    source_by_id = {passage.chunk_id: passage for passage in numerical_passages}
    cited_ids = list(dict.fromkeys(
        citation for item in numerical for citation in item.question.citations
    ))
    return TeachingResponse(
        student_id=payload.student_id,
        concept_id=payload.concept_id,
        mode="practice",
        intervention_category=(
            payload.recommendation.intervention_category
            if payload.recommendation is not None
            else None
        ),
        content=TeachingContent(
            key_idea=None,
            answer=None,
            explanation="Questions were generated and checked with the supported arithmetic rules.",
            steps=[],
            worked_example=None,
            common_mistake=None,
        ),
        practice_questions=[item.question for item in numerical],
        citations=cited_ids,
        sources=[
            TeachingSource(
                document_id=source_by_id[chunk_id].document_id,
                document_name=source_by_id[chunk_id].document_name,
                page_number=source_by_id[chunk_id].page_number,
                chunk_id=chunk_id,
                excerpt=source_by_id[chunk_id].text,
            )
            for chunk_id in cited_ids
        ],
        retrieval_method=retrieval.retrieval_method,
        insufficient_context=False,
        generation_mode=(
            "deterministic_python_fallback"
            if fallback_error is not None
            else "deterministic_python"
        ),
    )


def get_ollama_provider(request: Request) -> OllamaProvider:
    provider: OllamaProvider | None = getattr(request.app.state, "teaching_provider", None)
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local teaching provider is not initialized.",
        )
    return provider


@router.post("/explain-back", response_model=ExplainBackResult)
async def evaluate_explain_back(
    payload: ExplainBackSubmission,
    documents: Annotated[DocumentService, Depends(get_document_service)],
    provider: Annotated[OllamaProvider, Depends(get_ollama_provider)],
) -> ExplainBackResult:
    """Score an explanation against retrieved lesson evidence; never store its raw text."""
    retrieval = await run_in_threadpool(
        documents.retrieve,
        question=payload.question,
        document_id=payload.document_id,
        top_k=5,
    )
    if not retrieval.passages:
        raise HTTPException(status_code=422, detail="No relevant indexed passage is available to assess this explanation.")
    passages = "\n\n".join(
        f"[{passage.chunk_id}] {passage.text}" for passage in retrieval.passages
    )
    distributive_source = any(
        "distribut" in passage.text.casefold() or "partial product" in passage.text.casefold()
        for passage in retrieval.passages
    )
    evaluation_system = (
        "Assess conceptual understanding using only the supplied source passages. Return JSON matching the schema. "
        "Score 0 to 1 for accurate explanation of the core idea and reasoning. A verbatim or near-verbatim "
        "copy without explanation of why/how is weak evidence and must score at most 0.35. Do not reward length. "
        "Feedback must identify one specific strength or correction. Never include the learner's response verbatim."
    )
    if distributive_source:
        evaluation_system += (
            " For distributive multiplication, judge whether the learner explains splitting a factor into parts, "
            "multiplying each part by the other factor, and combining the partial products. Treat adding partial "
            "products as a correct step in this multiplication method; do not call that confusion with addition. "
            "A response that explains the split, the matching partial multiplications, and why recombining preserves "
            "the original product is strong evidence (score at least 0.8); naming a formal property is optional. "
            "Do not require or introduce symbolic formulas absent from the source."
        )
    try:
        raw = await provider.generate(
            system=evaluation_system,
            prompt=(
                f"Concept: {payload.concept_id}\nPrompt: {payload.question}\n"
                f"Retrieved source passages:\n{passages}\n\nLearner explanation:\n{payload.response_text}"
            ),
            response_schema=ExplainBackResult.model_json_schema(),
        )
        result = ExplainBackResult.model_validate(json.loads(raw))
    except (InvalidOllamaResponseError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=502, detail="The local model returned an invalid explain-back evaluation.") from error
    except OllamaUnavailableError as error:
        raise HTTPException(status_code=503, detail="Local Ollama service or configured model is unavailable.") from error
    except OllamaTimeoutError as error:
        raise HTTPException(status_code=504, detail="Local teaching model exceeded its configured timeout.") from error

    if result.evaluation_score >= 0.8:
        result = result.model_copy(update={
            "feedback": "You explained the source idea and how the steps connect. Try using the same reasoning on a new example."
        })
    elif result.evaluation_score >= 0.5:
        result = result.model_copy(update={
            "feedback": "You have part of the idea. Explain how each step helps produce the result, using the source example."
        })
    else:
        result = result.model_copy(update={
            "feedback": "Review the source example, then explain in your own words how its steps lead to the result."
        })

    event = LearnerInteractionEvent(
        event_id=uuid4().hex,
        student_id=payload.student_id,
        concept_id=payload.concept_id,
        event_type="explanation_submitted",
        question_type="practice",
        evaluation_score=result.evaluation_score,
        timestamp=datetime.now(timezone.utc),
    )
    try:
        _assessment_repository(documents).event_repository.insert(event, verified=True)
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not save explain-back evidence.") from error
    return result


@router.post("/generate", response_model=TeachingResponse)
async def generate_teaching(
    payload: TeachingRequest,
    documents: Annotated[DocumentService, Depends(get_document_service)],
    provider: Annotated[OllamaProvider, Depends(get_ollama_provider)],
) -> TeachingResponse:
    try:
        return await TeachingService(provider).generate(payload, documents=documents)
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail="Document not found.") from error
    except OllamaUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local Ollama service or configured model is unavailable.",
        ) from error
    except OllamaTimeoutError as error:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Local teaching model exceeded its configured timeout.",
        ) from error
    except InvalidOllamaResponseError as error:
        logger.warning("Teaching generation rejected model output: %s", error.reason)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Local teaching model returned invalid or unverifiable content ({error.reason}).",
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local teaching provider configuration is invalid.",
        ) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not retrieve the selected document context.",
        ) from error


@router.get("/assessments/eligibility", response_model=PracticeEligibilityResponse)
def get_practice_assessment_eligibility(
    documents: Annotated[DocumentService, Depends(get_document_service)],
    student_id: Annotated[str, Query(min_length=1, max_length=128)],
    concept_id: Annotated[str, Query(min_length=1, max_length=128)],
) -> PracticeEligibilityResponse:
    if not student_id.strip() or not concept_id.strip():
        raise HTTPException(status_code=422, detail="student_id and concept_id must not be blank.")
    try:
        return _assessment_repository(documents).get_stage_eligibility(
            student_id.strip(),
            concept_id.strip(),
        )
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not check assessment eligibility.") from error


@router.post("/assessments", response_model=PracticeAssessmentResponse, status_code=status.HTTP_201_CREATED)
async def create_practice_assessment(
    payload: PracticeAssessmentRequest,
    documents: Annotated[DocumentService, Depends(get_document_service)],
    provider: Annotated[OllamaProvider, Depends(get_ollama_provider)],
) -> PracticeAssessmentResponse:
    if payload.mode != "practice":
        raise HTTPException(status_code=422, detail="Practice assessments require mode='practice'.")
    repository = _assessment_repository(documents)
    if payload.assessment_stage == "delayed":
        eligibility = repository.get_stage_eligibility(payload.student_id, payload.concept_id)
        if not eligibility.delayed_available:
            raise HTTPException(
                status_code=409,
                detail="Delayed recall is available 24 hours after a completed assessment for this concept.",
            )
    try:
        generated = await _generate_practice(payload, documents=documents, provider=provider)
        if generated.insufficient_context or not generated.practice_questions:
            raise HTTPException(
                status_code=422,
                detail="No relevant indexed passages were found to build a practice test.",
            )
        return repository.create(
            payload.student_id,
            payload.concept_id,
            payload.question,
            generated,
            question_type=payload.assessment_stage,
        )
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail="Document not found.") from error
    except OllamaUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local Ollama service or configured model is unavailable.",
        ) from error
    except OllamaTimeoutError as error:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Local teaching model exceeded its configured timeout.",
        ) from error
    except InvalidOllamaResponseError as error:
        logger.warning("Practice assessment rejected model output: %s", error.reason)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Local teaching model returned invalid or unverifiable content ({error.reason}).",
        ) from error
    except UnsupportedMathSourceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except DelayedRecallNotReadyError as error:
        raise HTTPException(
            status_code=409,
            detail="Delayed recall is available 24 hours after a completed assessment for this concept.",
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local teaching provider configuration is invalid.",
        ) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not create the practice test.") from error


@router.post("/assessments/{assessment_id}/questions/{question_id}/start")
def start_practice_question(
    assessment_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    question_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    payload: PracticeQuestionStartRequest,
    documents: Annotated[DocumentService, Depends(get_document_service)],
) -> dict[str, str | bool]:
    try:
        _assessment_repository(documents).start_question(
            assessment_id, payload.student_id, question_id
        )
        return {"question_id": question_id, "started": True}
    except (AssessmentNotFoundError, AssessmentQuestionNotFoundError) as error:
        raise HTTPException(status_code=404, detail="Practice question not found for this student.") from error
    except AssessmentQuestionCompleteError as error:
        raise HTTPException(status_code=409, detail="This practice question is already complete.") from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not start the practice question.") from error


@router.post(
    "/assessments/{assessment_id}/questions/{question_id}/hints",
    response_model=PracticeHintResponse,
)
def request_practice_hint(
    assessment_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    question_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    payload: PracticeQuestionStartRequest,
    documents: Annotated[DocumentService, Depends(get_document_service)],
) -> PracticeHintResponse:
    try:
        return _assessment_repository(documents).request_hint(
            assessment_id, payload.student_id, question_id
        )
    except (AssessmentNotFoundError, AssessmentQuestionNotFoundError) as error:
        raise HTTPException(status_code=404, detail="Practice question not found for this student.") from error
    except (AssessmentQuestionCompleteError, HintLimitExceededError) as error:
        raise HTTPException(status_code=409, detail="No more hints are available for this question.") from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not retrieve the next hint.") from error


@router.post(
    "/assessments/{assessment_id}/questions/{question_id}/attempts",
    response_model=PracticeAttemptResult,
)
def submit_practice_attempt(
    assessment_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    question_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    payload: PracticeAttemptSubmission,
    documents: Annotated[DocumentService, Depends(get_document_service)],
) -> PracticeAttemptResult:
    try:
        return _assessment_repository(documents).submit_attempt(
            assessment_id, question_id, payload
        )
    except (AssessmentNotFoundError, AssessmentQuestionNotFoundError) as error:
        raise HTTPException(status_code=404, detail="Practice question not found for this student.") from error
    except (AssessmentQuestionCompleteError, AssessmentAlreadySubmittedError) as error:
        raise HTTPException(status_code=409, detail="This practice question has already been completed.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not grade the practice attempt.") from error


@router.post("/assessments/{assessment_id}/submit", response_model=PracticeSubmissionResult)
def submit_practice_assessment(
    assessment_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    payload: PracticeSubmission,
    documents: Annotated[DocumentService, Depends(get_document_service)],
) -> PracticeSubmissionResult:
    try:
        return _assessment_repository(documents).submit(
            assessment_id,
            payload.student_id,
            payload,
        )
    except AssessmentNotFoundError as error:
        raise HTTPException(status_code=404, detail="Practice test not found for this student.") from error
    except AssessmentAlreadySubmittedError as error:
        raise HTTPException(status_code=409, detail="This practice test has already been submitted.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=500, detail="Could not submit the practice test.") from error
