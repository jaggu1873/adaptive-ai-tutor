import test from 'node:test';
import assert from 'node:assert/strict';
import { createEventClient, createEventPayload, submitEventPayload } from '../src/event-client.js';

const session = { studentId: '1AB23CS001', studentName: 'Student Name' };
const eventOptions = {
  randomUUID: () => 'event-uuid-1',
  now: () => new Date('2026-12-06T10:30:00.000Z'),
};

test('event payload includes interaction metadata without client-reported correctness', () => {
  const payload = createEventPayload({
    session,
    eventType: 'answer_submitted',
    conceptId: 'artificial_neuron',
    isCorrect: false,
  }, eventOptions);

  assert.deepEqual(payload, {
    event_id: 'event-uuid-1',
    student_id: '1AB23CS001',
    concept_id: 'artificial_neuron',
    event_type: 'answer_submitted',
    timestamp: '2026-12-06T10:30:00.000Z',
  });
  assert.equal('student_name' in payload, false);
  assert.equal('question_id' in payload, false);
  assert.equal('attempt_number' in payload, false);
  assert.equal('response_text' in payload, false);
});

test('practice telemetry sends question metadata without answer text', () => {
  const payload = createEventPayload({
    session,
    eventType: 'answer_submitted',
    conceptId: 'multiplication_by_nine',
    isCorrect: true,
    questionId: 'question-1',
    attemptNumber: 1,
    usedHint: false,
  }, eventOptions);
  assert.equal(payload.question_id, 'question-1');
  assert.equal(payload.attempt_number, 1);
  assert.equal(payload.used_hint, false);
  assert.equal('is_correct' in payload, false);
  assert.equal('response_text' in payload, false);
});

test('behavior telemetry supports duration while omitting submitted answer text', () => {
  const payload = createEventPayload({
    session,
    eventType: 'answer_submitted',
    conceptId: 'fractions',
    isCorrect: false,
    questionId: 'server-question-7',
    attemptNumber: 1,
    usedHint: true,
    durationMs: 18300,
    responseText: 'student private response',
  }, eventOptions);
  assert.equal(payload.duration_ms, 18300);
  assert.equal('is_correct' in payload, false);
  assert.equal('response_text' in payload, false);
  assert.equal('answer' in payload, false);
});

test('lesson and practice lifecycle events are supported', () => {
  for (const eventType of ['lesson_opened', 'lesson_step_viewed', 'audio_paused', 'practice_test_started', 'question_revisited', 'test_submitted', 'test_abandoned']) {
    assert.equal(createEventPayload({ session, eventType, conceptId: 'fractions' }, eventOptions).event_type, eventType);
  }
});

test('question-start payload uses the signed-in student rather than a demo identity', async () => {
  const sendEvent = createEventClient({
    baseUrl: 'http://127.0.0.1:8000',
    getSession: () => session,
    randomUUID: eventOptions.randomUUID,
    now: eventOptions.now,
    fetchImpl: async (_url, request) => {
      const body = JSON.parse(request.body);
      assert.equal(body.student_id, '1AB23CS001');
      assert.notEqual(body.student_id, 'demo_student');
      return { ok: true, status: 201 };
    },
  });

  assert.equal(await sendEvent({ eventType: 'question_started', conceptId: 'artificial_neuron' }), 'submitted');
});

test('each separate interaction gets a fresh UUID', async () => {
  let nextId = 0;
  const ids = [];
  const sendEvent = createEventClient({
    baseUrl: 'http://127.0.0.1:8000',
    getSession: () => session,
    randomUUID: () => `unique-event-${++nextId}`,
    now: eventOptions.now,
    fetchImpl: async (_url, request) => {
      ids.push(JSON.parse(request.body).event_id);
      return { ok: true, status: 201 };
    },
  });

  await sendEvent({ eventType: 'question_started', conceptId: 'artificial_neuron' });
  await sendEvent({ eventType: 'answer_submitted', conceptId: 'artificial_neuron', isCorrect: true });
  assert.deepEqual(ids, ['unique-event-1', 'unique-event-2']);
});

test('missing student session skips submission', async () => {
  let fetchCount = 0;
  const sendEvent = createEventClient({
    baseUrl: 'http://127.0.0.1:8000',
    getSession: () => null,
    fetchImpl: async () => { fetchCount += 1; return { ok: true, status: 201 }; },
    ...eventOptions,
  });

  assert.equal(await sendEvent({ eventType: 'lesson_completed', conceptId: 'artificial_neuron' }), 'skipped');
  assert.equal(fetchCount, 0);
});

test('successful event submission posts to the shared backend events endpoint', async () => {
  let requestUrl;
  let requestOptions;
  const result = await submitEventPayload({ event_id: 'event-1' }, {
    baseUrl: 'http://127.0.0.1:8000/',
    fetchImpl: async (url, options) => {
      requestUrl = url;
      requestOptions = options;
      return { ok: true, status: 201 };
    },
  });

  assert.equal(result, 'submitted');
  assert.equal(requestUrl, 'http://127.0.0.1:8000/events');
  assert.equal(requestOptions.method, 'POST');
  assert.equal(requestOptions.headers['Content-Type'], 'application/json');
});

test('event client reads activity for the signed-in student from the existing events endpoint', async () => {
  let requestedUrl;
  const sendEvent = createEventClient({
    baseUrl: 'http://127.0.0.1:8000/',
    getSession: () => session,
    fetchImpl: async (url) => {
      requestedUrl = url;
      return { ok: true, json: async () => [{ event_type: 'answer_submitted' }] };
    },
  });
  const events = await sendEvent.listStudentEvents({ conceptId: 'multiplication_by_nine', limit: 20 });
  assert.equal(events.length, 1);
  assert.equal(requestedUrl, 'http://127.0.0.1:8000/events/1AB23CS001?limit=20&concept_id=multiplication_by_nine');
});

test('backend unavailability and duplicate IDs are resolved without retries', async () => {
  let attempts = 0;
  const unavailable = await submitEventPayload({ event_id: 'same-event-id' }, {
    baseUrl: 'http://127.0.0.1:8000',
    fetchImpl: async () => { attempts += 1; throw new Error('offline'); },
  });
  const duplicate = await submitEventPayload({ event_id: 'same-event-id' }, {
    baseUrl: 'http://127.0.0.1:8000',
    fetchImpl: async () => { attempts += 1; return { ok: false, status: 409 }; },
  });

  assert.equal(unavailable, 'unavailable');
  assert.equal(duplicate, 'duplicate');
  assert.equal(attempts, 2);
});

test('422 event validation is reported once with event context and no retry', async () => {
  let attempts = 0;
  const warnings = [];
  const originalWarn = console.warn;
  console.warn = (...args) => warnings.push(args);
  try {
    const result = await submitEventPayload({ event_id: 'event-422', event_type: 'practice_test_started' }, {
      baseUrl: 'http://127.0.0.1:8000',
      fetchImpl: async () => {
        attempts += 1;
        return { ok: false, status: 422, json: async () => ({ detail: [{ loc: ['body', 'event_type'], msg: 'Input should be a valid literal' }] }) };
      },
    });
    assert.equal(result, 'rejected');
  } finally {
    console.warn = originalWarn;
  }
  assert.equal(attempts, 1);
  assert.equal(warnings.length, 1);
  assert.equal(warnings[0][1].event_type, 'practice_test_started');
});

test('unsupported types and missing concept IDs are skipped', () => {
  assert.equal(createEventPayload({ session, eventType: 'lesson_started', conceptId: 'artificial_neuron' }, eventOptions), null);
  assert.equal(createEventPayload({ session, eventType: 'lesson_completed', conceptId: null }, eventOptions), null);
});
