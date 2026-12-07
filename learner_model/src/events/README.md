# Learner event API and SQLite storage

The event router is registered on the existing FastAPI app. It does not feed
events into the ANN or calculate learner features.

## Event fields

`POST /events` accepts `event_id`, `student_id`, `concept_id`, `event_type`,
and a timezone-aware `timestamp`. Optional observations are `question_id`,
`attempt_number`, `is_correct`, `used_hint`, `confidence` (0–100), and
`response_text`. Supported event types follow the learner dataset event
specification. Unknown fields and event types are rejected.

Example request:

```json
{
  "event_id": "event-001",
  "student_id": "demo_student",
  "concept_id": "artificial_neuron",
  "event_type": "answer_submitted",
  "question_id": "question-01",
  "attempt_number": 1,
  "is_correct": true,
  "used_hint": false,
  "confidence": 75,
  "response_text": "The neuron combines inputs.",
  "timestamp": "2026-12-06T10:30:00Z"
}
```

`POST /events` returns the stored event with HTTP 201. Reusing an `event_id`
does not overwrite the first event; the duplicate receives HTTP 409.

`GET /events/{student_id}` returns that student's events in timestamp order.
Optional query parameters are `concept_id` and `limit` (1–500, default 100).
An empty result is an empty JSON list.

## Storage

The default SQLite file is
`learner_model/data/runtime/learner_events.sqlite3`. Set
`LEARNER_EVENTS_DB_PATH` to use a different file. The table is initialized
automatically. Connections use parameterized statements, explicit transaction
contexts, and are closed after each operation. The repository's existing
`.gitignore` ignores `learner_model/data/`, including runtime databases.

## Limitations

This stores raw supplied events only. It does not aggregate the ten ANN
features, infer missing observations, authenticate callers, or synchronize
events with frontend localStorage. SQLite is intended for the local prototype;
database migration/concurrency needs should be revisited before multi-process
deployment.
