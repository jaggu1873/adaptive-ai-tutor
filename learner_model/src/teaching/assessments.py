"""SQLite-backed practice tests with answer keys kept on the server."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Annotated

from src.teaching.arithmetic import (
    ArithmeticValidationError,
    evaluate_arithmetic,
    format_fraction,
    numeric_answer_matches,
)
from src.teaching.schemas import TeachingResponse
from src.events.repository import EventRepository
from src.events.schemas import LearnerInteractionEvent


PracticeText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class PracticeAssessmentQuestion(BaseModel):
    question_id: str
    question: str
    answer_kind: str
    options: list[str] = Field(default_factory=list)
    source_references: list[str]
    question_type: str = "practice"
    learning_stage: str = "independent_practice"
    hints_available: int = Field(default=3, ge=0, le=3)


class PracticeAssessmentResponse(BaseModel):
    assessment_id: str
    student_id: str
    concept_id: str
    title: str
    questions: list[PracticeAssessmentQuestion]
    evaluation_note: str
    generation_mode: str = "source_grounded"


class PracticeEligibilityResponse(BaseModel):
    student_id: str
    concept_id: str
    delayed_available: bool
    delayed_eligible_at: str | None = None
    delayed_hours_remaining: float | None = None
    delayed_reason: str
    prior_practice_count: int = 0
    prior_diagnostic_count: int = 0
    prior_transfer_count: int = 0
    prior_delayed_count: int = 0


class PracticeAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    answer: PracticeText
    used_hint: bool = False


class PracticeSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    answers: list[PracticeAnswer] = Field(min_length=1, max_length=10)


class PracticeAttemptSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    answer: PracticeText
    confidence: float = Field(ge=0, le=100, allow_inf_nan=False)


class PracticeHintResponse(BaseModel):
    question_id: str
    hint_level: int = Field(ge=1, le=3)
    hint: str
    hints_remaining: int = Field(ge=0, le=2)


class PracticeQuestionStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class PracticeAttemptResult(BaseModel):
    assessment_id: str
    question_id: str
    attempt_number: int = Field(ge=1, le=2)
    correct: bool
    independent_attempt: bool
    retry_available: bool
    answer_revealed: bool
    correct_answer: str | None = None
    explanation: str | None = None
    assessment_completed: bool
    correct_count: int | None = None
    question_count: int | None = None
    score_percentage: float | None = None


class PracticeQuestionResult(BaseModel):
    question_id: str
    question: str
    submitted_answer: str
    correct: bool
    correct_answer: str
    explanation: str
    source_references: list[str]
    used_hint: bool


class PracticeSubmissionResult(BaseModel):
    assessment_id: str
    student_id: str
    concept_id: str
    correct_count: int
    question_count: int
    score_percentage: float
    questions: list[PracticeQuestionResult]
    recommended_next_activity: str


class AssessmentNotFoundError(Exception):
    pass


class AssessmentAlreadySubmittedError(Exception):
    pass


class AssessmentQuestionNotFoundError(Exception):
    pass


class AssessmentQuestionCompleteError(Exception):
    pass


class HintLimitExceededError(Exception):
    pass


class DelayedRecallNotReadyError(Exception):
    pass


def _normalized_answer(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())


def _is_correct(question: dict[str, object], answer: str) -> bool:
    expression = question.get("arithmetic_expression")
    expected = str(question.get("answer", ""))
    if isinstance(expression, str):
        return numeric_answer_matches(answer, evaluate_arithmetic(expression))
    if question.get("answer_kind") in {"numeric", "calculation"}:
        try:
            return numeric_answer_matches(answer, evaluate_arithmetic(expected))
        except ArithmeticValidationError:
            pass
    return bool(answer.strip()) and _normalized_answer(answer) == _normalized_answer(expected)


def _progressive_hints(question: str, expression: str | None) -> list[str]:
    normalized = question.casefold()
    if "multiply" in normalized and ("nine" in normalized or " 9" in normalized):
        return [
            "Think about the nearby multiple of ten.",
            "The source method uses ten times the number, then adjusts by the original number.",
            "Work out the ten-times value first, then apply the subtraction direction taught in the source.",
        ]
    if "hcf" in normalized or "gcd" in normalized:
        return [
            "Look for values that divide both numbers evenly.",
            "List the common factors of both numbers.",
            "Choose the greatest value that appears in both factor lists.",
        ]
    if "lcm" in normalized:
        return [
            "Think about multiples of each number.",
            "List a few multiples for both values until they overlap.",
            "Choose the first positive multiple common to both lists.",
        ]
    if "squared" in normalized or "square" in normalized:
        return [
            "A square uses the same number twice.",
            "Set up the number multiplied by itself.",
            "Multiply the two equal factors and check the size of your result.",
        ]
    if "prime factorization" in normalized:
        return [
            "Break the number into factors that multiply back to it.",
            "Keep splitting any factor that is not prime.",
            "Stop when every factor is prime, including repeated factors.",
        ]
    if expression:
        return [
            "Identify the operation and the values it applies to.",
            f"Set up the calculation in this order: {expression}.",
            "Calculate one step at a time, then check whether the result is reasonable.",
        ]
    return [
        "Revisit the cited source passage and find the idea this question tests.",
        "Compare the choices with the relationship stated in the source.",
        "Rule out any choice that reverses or adds to the source's explanation.",
    ]


class PracticeAssessmentRepository:
    """Persist answer keys and final correctness only; never store submitted text."""

    def __init__(
        self,
        database_path: str | Path,
        event_repository: EventRepository | None = None,
    ) -> None:
        self.database_path = Path(database_path).expanduser()
        self.event_repository = event_repository or EventRepository()

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute(
            """CREATE TABLE IF NOT EXISTS practice_assessments (
                assessment_id TEXT PRIMARY KEY,
                student_id TEXT NOT NULL,
                concept_id TEXT NOT NULL,
                title TEXT NOT NULL,
                questions_json TEXT NOT NULL,
                submitted_at TEXT,
                results_json TEXT,
                attempts_json TEXT NOT NULL DEFAULT '{}'
            )"""
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(practice_assessments)")}
        if "attempts_json" not in columns:
            connection.execute(
                "ALTER TABLE practice_assessments ADD COLUMN attempts_json TEXT NOT NULL DEFAULT '{}'"
            )
        return connection

    def create(
        self,
        student_id: str,
        concept_id: str,
        title: str,
        response: TeachingResponse,
        *,
        question_type: str = "practice",
    ) -> PracticeAssessmentResponse:
        assessment_id = uuid4().hex
        source_labels = {
            source.chunk_id: f"{source.document_name} · page {source.page_number}"
            for source in response.sources
        }
        questions = []
        for item in response.practice_questions:
            answer_kind = item.question_type or ("calculation" if item.arithmetic_expression else "conceptual")
            options = item.options if answer_kind == "multiple_choice" else []
            if answer_kind == "multiple_choice" and (len(options) < 2 or _normalized_answer(item.answer) not in {_normalized_answer(option) for option in options}):
                answer_kind = "calculation" if item.arithmetic_expression else "short_text"
                options = []
            questions.append({
                "question_id": uuid4().hex,
                "question_type": question_type,
                "question": item.question,
                "answer_kind": answer_kind,
                "options": options,
                "arithmetic_expression": item.arithmetic_expression,
                "answer": item.answer,
                "explanation": item.explanation,
                "citations": item.citations,
                "misconception_options": item.misconception_options,
                "hints": _progressive_hints(item.question, item.arithmetic_expression),
                "source_references": list(dict.fromkeys(source_labels[citation] for citation in item.citations if citation in source_labels)),
            })
        with closing(self._connect()) as connection, connection:
            if question_type == "delayed":
                cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
                prior = connection.execute(
                    "SELECT submitted_at, questions_json FROM practice_assessments WHERE student_id = ? AND concept_id = ? AND submitted_at IS NOT NULL ORDER BY submitted_at DESC",
                    (student_id, concept_id),
                ).fetchall()
                eligible = any(
                    datetime.fromisoformat(item["submitted_at"]).astimezone(timezone.utc) <= cutoff
                    and all(
                        question.get("question_type", "practice") == "practice"
                        for question in json.loads(item["questions_json"])
                    )
                    for item in prior
                )
                if not eligible:
                    raise DelayedRecallNotReadyError(concept_id)
            connection.execute(
                """INSERT INTO practice_assessments (
                    assessment_id, student_id, concept_id, title, questions_json,
                    submitted_at, results_json, attempts_json
                ) VALUES (?, ?, ?, ?, ?, NULL, NULL, '{}')""",
                (assessment_id, student_id, concept_id, title, json.dumps(questions)),
            )
        self._record_event(
            student_id,
            concept_id,
            "practice_test_started",
            question_type=question_type,
        )
        return PracticeAssessmentResponse(
            assessment_id=assessment_id,
            student_id=student_id,
            concept_id=concept_id,
            title=title,
            questions=[
                PracticeAssessmentQuestion(
                    question_id=item["question_id"],
                    question=item["question"],
                    answer_kind=item["answer_kind"],
                    options=item["options"],
                    source_references=item["source_references"],
                    question_type=question_type,
                    learning_stage={
                        "diagnostic": "baseline_before_teaching",
                        "practice": "independent_practice",
                        "transfer": "independent_transfer",
                        "delayed": "delayed_recall",
                    }[question_type],
                    hints_available=len(item["hints"]),
                )
                for item in questions
            ],
            evaluation_note=(
                "The local model could not verify enough questions against the source. These "
                "source-matched calculation questions were generated in Python and checked "
                "with the taught arithmetic operation."
                if response.generation_mode == "deterministic_python_fallback"
                else
                "Numeric answers use the backend's restricted arithmetic evaluator. "
                "Short-text answers use normalized exact matching; alternate wording may be marked incorrect."
            ),
            generation_mode=response.generation_mode,
        )

    def get_stage_eligibility(self, student_id: str, concept_id: str) -> PracticeEligibilityResponse:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=24)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT submitted_at, questions_json FROM practice_assessments WHERE student_id = ? AND concept_id = ? AND submitted_at IS NOT NULL ORDER BY submitted_at DESC",
                (student_id, concept_id),
            ).fetchall()

        stage_counts = {"practice": 0, "diagnostic": 0, "transfer": 0, "delayed": 0}
        practice_times: list[datetime] = []
        delayed_available = False
        for row in rows:
            submitted_at = datetime.fromisoformat(row["submitted_at"]).astimezone(timezone.utc)
            questions = json.loads(row["questions_json"])
            stage = questions[0].get("question_type", "practice") if questions else "practice"
            if stage in stage_counts:
                stage_counts[stage] += 1
            if all(q.get("question_type", "practice") == "practice" for q in questions) and questions:
                practice_times.append(submitted_at)
                if submitted_at <= cutoff:
                    delayed_available = True

        if delayed_available:
            delayed_eligible_at = None
            delayed_hours_remaining = 0.0
            delayed_reason = "Available now — at least 24 hours have passed since a completed practice session on this topic."
        elif practice_times:
            earliest_eligible = min(t + timedelta(hours=24) for t in practice_times)
            remaining_hours = max(0.0, (earliest_eligible - now).total_seconds() / 3600.0)
            delayed_eligible_at = earliest_eligible.isoformat()
            delayed_hours_remaining = round(remaining_hours, 2)
            whole_hours = int(remaining_hours)
            whole_minutes = max(1, int(round((remaining_hours - whole_hours) * 60)))
            delayed_reason = f"Available in {whole_hours}h {whole_minutes}m (24 hours after your completed practice)."
        else:
            delayed_eligible_at = None
            delayed_hours_remaining = None
            delayed_reason = "Complete a practice session on this topic first; memory recall unlocks 24 hours later."

        return PracticeEligibilityResponse(
            student_id=student_id,
            concept_id=concept_id,
            delayed_available=delayed_available,
            delayed_eligible_at=delayed_eligible_at,
            delayed_hours_remaining=delayed_hours_remaining,
            delayed_reason=delayed_reason,
            prior_practice_count=stage_counts["practice"],
            prior_diagnostic_count=stage_counts["diagnostic"],
            prior_transfer_count=stage_counts["transfer"],
            prior_delayed_count=stage_counts["delayed"],
        )

    def start_question(self, assessment_id: str, student_id: str, question_id: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM practice_assessments WHERE assessment_id = ? AND student_id = ?",
                (assessment_id, student_id),
            ).fetchone()
            if row is None or row["submitted_at"] is not None:
                raise AssessmentNotFoundError(assessment_id)
            questions = json.loads(row["questions_json"])
            if not any(item["question_id"] == question_id for item in questions):
                raise AssessmentQuestionNotFoundError(question_id)
            attempts = json.loads(row["attempts_json"] or "{}")
            state = attempts.setdefault(question_id, {"attempts": [], "hint_level": 0})
            if state.get("completed"):
                raise AssessmentQuestionCompleteError(question_id)
            if state.get("started_at") is None:
                state["started_at"] = datetime.now(timezone.utc).isoformat()
            connection.execute(
                "UPDATE practice_assessments SET attempts_json = ? WHERE assessment_id = ?",
                (json.dumps(attempts), assessment_id),
            )
        self._record_event(
            student_id,
            row["concept_id"],
            "question_viewed",
            question_id=question_id,
            question_type=next((item.get("question_type", "practice") for item in questions if item["question_id"] == question_id), "practice"),
            attempt_number=len(state["attempts"]) + 1,
        )

    def request_hint(self, assessment_id: str, student_id: str, question_id: str) -> PracticeHintResponse:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM practice_assessments WHERE assessment_id = ? AND student_id = ?",
                (assessment_id, student_id),
            ).fetchone()
            if row is None or row["submitted_at"] is not None:
                raise AssessmentNotFoundError(assessment_id)
            questions = json.loads(row["questions_json"])
            question = next((item for item in questions if item["question_id"] == question_id), None)
            if question is None:
                raise AssessmentQuestionNotFoundError(question_id)
            attempts = json.loads(row["attempts_json"] or "{}")
            state = attempts.setdefault(question_id, {"attempts": [], "hint_level": 0})
            if state.get("completed"):
                raise AssessmentQuestionCompleteError(question_id)
            if question.get("question_type", "practice") != "practice":
                raise HintLimitExceededError(question_id)
            hints = question.get("hints", [])
            next_level = int(state.get("hint_level", 0)) + 1
            if next_level > min(3, len(hints)):
                raise HintLimitExceededError(question_id)
            state["hint_level"] = next_level
            connection.execute(
                "UPDATE practice_assessments SET attempts_json = ? WHERE assessment_id = ?",
                (json.dumps(attempts), assessment_id),
            )
        self._record_event(
            student_id,
            row["concept_id"],
            "hint_requested",
            question_id=question_id,
            question_type=question.get("question_type", "practice"),
            hint_level=next_level,
        )
        return PracticeHintResponse(
            question_id=question_id,
            hint_level=next_level,
            hint=hints[next_level - 1],
            hints_remaining=min(3, len(hints)) - next_level,
        )

    def submit_attempt(
        self,
        assessment_id: str,
        question_id: str,
        submission: PracticeAttemptSubmission,
    ) -> PracticeAttemptResult:
        event_values: dict[str, object]
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM practice_assessments WHERE assessment_id = ? AND student_id = ?",
                (assessment_id, submission.student_id),
            ).fetchone()
            if row is None:
                raise AssessmentNotFoundError(assessment_id)
            questions = json.loads(row["questions_json"])
            question = next((item for item in questions if item["question_id"] == question_id), None)
            if question is None:
                raise AssessmentQuestionNotFoundError(question_id)
            if row["submitted_at"] is not None:
                raise AssessmentQuestionCompleteError(question_id)
            attempts = json.loads(row["attempts_json"] or "{}")
            state = attempts.setdefault(question_id, {"attempts": [], "hint_level": 0})
            previous = state["attempts"]
            if state.get("completed") or len(previous) >= 2:
                raise AssessmentQuestionCompleteError(question_id)

            attempt_number = len(previous) + 1
            is_correct = _is_correct(question, submission.answer)
            hint_level = int(state.get("hint_level", 0))
            independent = hint_level == 0 if attempt_number == 1 else hint_level == int(previous[-1]["hint_level"])
            misconception_options = question.get("misconception_options", {})
            misconception_category = (
                misconception_options.get(submission.answer)
                if not is_correct and isinstance(misconception_options, dict)
                else None
            )
            misconception_assessed = True if misconception_options else None
            now = datetime.now(timezone.utc)
            started_at = state.get("attempt_started_at", state.get("started_at"))
            duration_ms = None
            if started_at:
                duration_ms = max(
                    0,
                    min(86_400_000, int((now - datetime.fromisoformat(started_at)).total_seconds() * 1000)),
                )
            attempt_data = {
                "attempt_number": attempt_number,
                "is_correct": is_correct,
                "confidence": submission.confidence,
                "independent_attempt": independent,
                "hint_level": hint_level,
                "duration_ms": duration_ms,
                "misconception_assessed": misconception_assessed,
                "misconception_category": misconception_category,
                "timestamp": now.isoformat(),
            }
            previous.append(attempt_data)
            question_type = question.get("question_type", "practice")
            completed = is_correct or attempt_number == 2 or question_type != "practice"
            state["completed"] = completed
            if not completed:
                state["attempt_started_at"] = now.isoformat()

            completed_questions = [
                item_id for item_id, item_state in attempts.items() if item_state.get("completed")
            ]
            assessment_completed = len(completed_questions) == len(questions)
            correct_count = sum(
                bool(attempts[item["question_id"]]["attempts"][-1]["is_correct"])
                for item in questions
                if attempts.get(item["question_id"], {}).get("completed")
            )
            score_percentage = 100.0 * correct_count / len(questions) if assessment_completed else None
            result_data = {
                "correct_count": correct_count,
                "question_count": len(questions),
                "score_percentage": score_percentage,
            }
            connection.execute(
                "UPDATE practice_assessments SET attempts_json = ?, submitted_at = ?, results_json = ? WHERE assessment_id = ?",
                (
                    json.dumps(attempts),
                    now.isoformat() if assessment_completed else None,
                    json.dumps(result_data) if assessment_completed else None,
                    assessment_id,
                ),
            )
            event_values = {
                "question_type": question_type,
                "attempt_number": attempt_number,
                "is_correct": is_correct,
                "confidence": submission.confidence,
                "used_hint": hint_level > 0 if attempt_number == 1 else hint_level > int(previous[-2]["hint_level"]),
                "independent_attempt": independent,
                "misconception_assessed": misconception_assessed,
                "misconception_category": misconception_category,
                "duration_ms": duration_ms,
            }
            concept_id = row["concept_id"]

        self._record_event(
            submission.student_id,
            concept_id,
            "answer_submitted",
            question_id=question_id,
            **event_values,
        )
        if assessment_completed:
            self._record_event(submission.student_id, concept_id, "test_submitted")
        return PracticeAttemptResult(
            assessment_id=assessment_id,
            question_id=question_id,
            attempt_number=attempt_number,
            correct=is_correct,
            independent_attempt=independent,
            retry_available=not is_correct and attempt_number == 1 and question_type == "practice",
            answer_revealed=completed,
            correct_answer=question["answer"] if completed else None,
            explanation=question["explanation"] if completed else None,
            assessment_completed=assessment_completed,
            correct_count=correct_count if assessment_completed else None,
            question_count=len(questions) if assessment_completed else None,
            score_percentage=score_percentage,
        )

    def _record_event(
        self,
        student_id: str,
        concept_id: str,
        event_type: str,
        **values: object,
    ) -> None:
        event = LearnerInteractionEvent(
            event_id=uuid4().hex,
            student_id=student_id,
            concept_id=concept_id,
            event_type=event_type,
            timestamp=datetime.now(timezone.utc),
            **values,
        )
        self.event_repository.insert(event, verified=True)

    def submit(self, assessment_id: str, student_id: str, submission: PracticeSubmission) -> PracticeSubmissionResult:
        answer_by_id = {item.question_id: item for item in submission.answers}
        if len(answer_by_id) != len(submission.answers):
            raise ValueError("Each practice question may be answered only once.")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM practice_assessments WHERE assessment_id = ? AND student_id = ?",
                (assessment_id, student_id),
            ).fetchone()
            if row is None:
                raise AssessmentNotFoundError(assessment_id)
            if row["submitted_at"] is not None:
                raise AssessmentAlreadySubmittedError(assessment_id)
            questions = json.loads(row["questions_json"])
            expected_ids = {item["question_id"] for item in questions}
            if set(answer_by_id) != expected_ids:
                raise ValueError("Submit one answer for every question in this test.")

            results = []
            for item in questions:
                answer = answer_by_id[item["question_id"]]
                results.append({
                    "question_id": item["question_id"],
                    "question": item["question"],
                    "submitted_answer": answer.answer,
                    "correct": _is_correct(item, answer.answer),
                    "correct_answer": item["answer"],
                    "explanation": item["explanation"],
                    "source_references": item["source_references"],
                    "used_hint": answer.used_hint,
                })
            correct_count = sum(item["correct"] for item in results)
            result_data = {
                "correct_count": correct_count,
                "question_count": len(results),
                "questions": [
                    {key: value for key, value in item.items() if key != "submitted_answer"}
                    for item in results
                ],
            }
            connection.execute(
                "UPDATE practice_assessments SET submitted_at = ?, results_json = ? WHERE assessment_id = ?",
                (datetime.now(timezone.utc).isoformat(), json.dumps(result_data), assessment_id),
            )

        percentage = 100 * correct_count / len(results)
        next_activity = (
            "Review the incorrect answers and their source passages."
            if correct_count < len(results)
            else "Continue with a new practice test or return to the lesson."
        )
        return PracticeSubmissionResult(
            assessment_id=assessment_id,
            student_id=student_id,
            concept_id=row["concept_id"],
            correct_count=correct_count,
            question_count=len(results),
            score_percentage=percentage,
            questions=[PracticeQuestionResult(**item) for item in results],
            recommended_next_activity=next_activity,
        )
