"""SQLite repository for durable learner interaction events."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Iterator

from src.events.schemas import LearnerInteractionEvent


EVENT_DATABASE_ENV = "LEARNER_EVENTS_DB_PATH"
LEARNER_MODEL_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_PATH = LEARNER_MODEL_ROOT / "data" / "runtime" / "learner_events.sqlite3"


def event_repository_for_documents(
    documents_database_path: str | Path | None = None,
) -> "EventRepository":
    configured_path = os.getenv(EVENT_DATABASE_ENV)
    if configured_path:
        return EventRepository(configured_path)
    if documents_database_path is not None:
        return EventRepository(Path(documents_database_path).expanduser().with_name("learner_events.sqlite3"))
    return EventRepository()


class DuplicateEventIDError(Exception):
    """Raised when an event_id has already been persisted."""


class EventRepository:
    """Persist events in SQLite, opening and closing one connection per operation."""

    def __init__(self, database_path: str | Path | None = None) -> None:
        configured_path = database_path or os.getenv(EVENT_DATABASE_ENV)
        self.database_path = Path(configured_path).expanduser() if configured_path else DEFAULT_DATABASE_PATH

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS learner_events (
                        event_id TEXT PRIMARY KEY,
                        student_id TEXT NOT NULL,
                        concept_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        question_id TEXT,
                        attempt_number INTEGER,
                        is_correct INTEGER,
                        used_hint INTEGER,
                        question_type TEXT,
                        independent_attempt INTEGER,
                        misconception_assessed INTEGER,
                        misconception_category TEXT,
                        evaluation_score REAL,
                        hint_level INTEGER,
                        confidence REAL,
                        duration_ms INTEGER,
                        response_text TEXT,
                        timestamp TEXT NOT NULL,
                        is_verified INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                columns = {row[1] for row in connection.execute("PRAGMA table_info(learner_events)")}
                migrations = {
                    "duration_ms": "INTEGER",
                    "question_type": "TEXT",
                    "independent_attempt": "INTEGER",
                    "misconception_assessed": "INTEGER",
                    "misconception_category": "TEXT",
                    "evaluation_score": "REAL",
                    "hint_level": "INTEGER",
                    "is_verified": "INTEGER NOT NULL DEFAULT 0",
                }
                for name, column_type in migrations.items():
                    if name not in columns:
                        connection.execute(
                            f"ALTER TABLE learner_events ADD COLUMN {name} {column_type}"
                        )
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create the database parent directory and event table if absent."""
        with self._connection():
            pass

    def insert(
        self,
        event: LearnerInteractionEvent,
        *,
        verified: bool = False,
    ) -> LearnerInteractionEvent:
        """Insert without overwriting; only server assessment code marks evidence verified."""
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO learner_events (
                    event_id, student_id, concept_id, event_type, question_id,
                    attempt_number, is_correct, used_hint, question_type,
                    independent_attempt, misconception_assessed,
                    misconception_category, evaluation_score, hint_level,
                    confidence, duration_ms, response_text, timestamp, is_verified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO NOTHING
                """,
                (
                    event.event_id,
                    event.student_id,
                    event.concept_id,
                    event.event_type,
                    event.question_id,
                    event.attempt_number,
                    None if event.is_correct is None else int(event.is_correct),
                    None if event.used_hint is None else int(event.used_hint),
                    event.question_type,
                    None if event.independent_attempt is None else int(event.independent_attempt),
                    None if event.misconception_assessed is None else int(event.misconception_assessed),
                    event.misconception_category,
                    event.evaluation_score,
                    event.hint_level,
                    event.confidence,
                    event.duration_ms,
                    event.response_text,
                    event.timestamp.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                    int(verified),
                ),
            )
            if cursor.rowcount == 0:
                raise DuplicateEventIDError(event.event_id)
        return event.model_copy(update={"is_verified": verified})

    def get_verified_for_student(
        self,
        student_id: str,
        *,
        concept_id: str | None = None,
    ) -> list[LearnerInteractionEvent]:
        """Return only events emitted or verified by server assessment logic."""
        conditions = ["student_id = ?", "is_verified = 1"]
        parameters: list[str] = [student_id]
        if concept_id is not None:
            conditions.append("concept_id = ?")
            parameters.append(concept_id)
        query = f"""
            SELECT event_id, student_id, concept_id, event_type, question_id,
                   attempt_number, is_correct, used_hint, question_type,
                   independent_attempt, misconception_assessed,
                   misconception_category, evaluation_score, hint_level,
                   confidence, duration_ms, response_text, timestamp, is_verified
            FROM learner_events
            WHERE {' AND '.join(conditions)}
            ORDER BY timestamp ASC, event_id ASC
        """
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._event_from_row(row) for row in rows]

    def get_for_student(
        self,
        student_id: str,
        *,
        concept_id: str | None = None,
        limit: int = 100,
    ) -> list[LearnerInteractionEvent]:
        """Return a student's events in timestamp order, newest last."""
        conditions = ["student_id = ?"]
        parameters: list[str | int] = [student_id]
        if concept_id is not None:
            conditions.append("concept_id = ?")
            parameters.append(concept_id)
        parameters.append(limit)
        query = f"""
            SELECT event_id, student_id, concept_id, event_type, question_id,
                   attempt_number, is_correct, used_hint, question_type,
                   independent_attempt, misconception_assessed,
                   misconception_category, evaluation_score, hint_level,
                   confidence, duration_ms, response_text, timestamp, is_verified
            FROM learner_events
            WHERE {' AND '.join(conditions)}
            ORDER BY timestamp ASC, event_id ASC
            LIMIT ?
        """
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._event_from_row(row) for row in rows]

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> LearnerInteractionEvent:
        values = dict(row)
        for field in (
            "is_correct",
            "used_hint",
            "independent_attempt",
            "misconception_assessed",
            "is_verified",
        ):
            if values[field] is not None:
                values[field] = bool(values[field])
        return LearnerInteractionEvent.model_validate(values)
