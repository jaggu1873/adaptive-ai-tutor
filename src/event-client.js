import { getStudentSession } from './student-session.js';

const SUPPORTED_EVENT_TYPES = new Set([
  'question_started',
  'practice_test_started',
  'question_viewed',
  'question_revisited',
  'answer_changed',
  'answer_submitted',
  'test_submitted',
  'test_abandoned',
  'hint_requested',
  'lesson_opened',
  'lesson_step_viewed',
  'lesson_step_completed',
  'audio_started',
  'audio_paused',
  'audio_resumed',
  'audio_replayed',
  'lesson_navigated_away',
  'full_answer_requested',
  'explanation_submitted',
  'transfer_attempted',
  'delayed_assessment_submitted',
  'lesson_completed',
]);

export function createEventPayload(
  { session, eventType, conceptId, isCorrect, questionId, attemptNumber, usedHint, durationMs },
  { randomUUID = () => globalThis.crypto?.randomUUID?.(), now = () => new Date() } = {},
) {
  if (!session?.studentId || !SUPPORTED_EVENT_TYPES.has(eventType)) return null;
  if (typeof conceptId !== 'string' || !conceptId.trim()) return null;

  const eventId = randomUUID();
  if (typeof eventId !== 'string' || !eventId.trim()) return null;

  let timestamp;
  try {
    timestamp = now().toISOString();
  } catch {
    return null;
  }

  const payload = {
    event_id: eventId,
    student_id: session.studentId,
    concept_id: conceptId.trim(),
    event_type: eventType,
    timestamp,
  };

  if (typeof questionId === 'string' && questionId.trim()) payload.question_id = questionId.trim();
  if (Number.isInteger(attemptNumber) && attemptNumber >= 1 && attemptNumber <= 1000) {
    payload.attempt_number = attemptNumber;
  }
  if (typeof usedHint === 'boolean') payload.used_hint = usedHint;
  if (Number.isInteger(durationMs) && durationMs >= 0 && durationMs <= 86_400_000) payload.duration_ms = durationMs;

  return payload;
}

export async function submitEventPayload(payload, { baseUrl, fetchImpl = globalThis.fetch } = {}) {
  if (!payload || typeof fetchImpl !== 'function' || typeof baseUrl !== 'string' || !baseUrl.trim()) {
    return 'skipped';
  }

  try {
    const response = await fetchImpl(`${baseUrl.replace(/\/+$/, '')}/events`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });

    if (response.status === 409) return 'duplicate';
    if (response.ok) return 'submitted';
    if (response.status === 422) {
      const validation = await response.json().catch(() => null);
      console.warn('Learner event rejected by backend schema.', {
        status: response.status,
        event_type: payload.event_type,
        validation: validation?.detail,
      });
    }
    return 'rejected';
  } catch {
    return 'unavailable';
  }
}

export function createEventClient({
  baseUrl,
  getSession = getStudentSession,
  fetchImpl = globalThis.fetch,
  randomUUID = () => globalThis.crypto?.randomUUID?.(),
  now = () => new Date(),
} = {}) {
  const apiBaseUrl = typeof baseUrl === 'string' ? baseUrl.replace(/\/+$/, '') : '';
  const sendLearnerEvent = async function sendLearnerEvent(event) {
    let session;
    try {
      session = getSession();
    } catch {
      return 'skipped';
    }

    let payload;
    try {
      payload = createEventPayload(event ? { ...event, session } : {}, { randomUUID, now });
    } catch {
      return 'skipped';
    }
    if (!payload) return 'skipped';

    // No retry is attempted: a network failure must not create a new event ID
    // for the same interaction or delay the learner's action.
    return submitEventPayload(payload, { baseUrl, fetchImpl });
  };

  sendLearnerEvent.listStudentEvents = async ({ conceptId = null, limit = 500 } = {}) => {
    let session;
    try {
      session = getSession();
    } catch {
      session = null;
    }
    if (!session?.studentId) throw new Error('Sign in to view recorded learning activity.');
    if (!apiBaseUrl) throw new Error('The local tutor API base URL is not configured.');
    const query = new URLSearchParams({ limit: String(limit) });
    if (conceptId) query.set('concept_id', conceptId);
    let response;
    try {
      response = await fetchImpl(`${apiBaseUrl}/events/${encodeURIComponent(session.studentId)}?${query}`, { method: 'GET' });
    } catch {
      throw new Error('Could not reach the local tutor backend.');
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(data?.detail || `The local tutor backend returned HTTP ${response.status}.`);
    if (!Array.isArray(data)) throw new Error('The local tutor returned an invalid activity response.');
    return data;
  };

  return sendLearnerEvent;
}
