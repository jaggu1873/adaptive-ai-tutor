import test from 'node:test';
import assert from 'node:assert/strict';
import { createTeachingClient, createTeachingRequest, TeachingApiError } from '../src/teaching-client.js';

test('teaching request uses the signed-in student and existing response contract', () => {
  assert.deepEqual(createTeachingRequest({
    session: { studentId: 'student-42', studentName: 'Harinath' },
    conceptId: 'artificial_neuron',
    mode: 'explain',
    question: ' Explain artificial neurons. ',
    documentId: 'a'.repeat(32),
  }), {
    student_id: 'student-42',
    concept_id: 'artificial_neuron',
    mode: 'explain',
    question: 'Explain artificial neurons.',
    top_k: 5,
    practice_question_count: 3,
    document_id: 'a'.repeat(32),
  });
});

test('teaching request rejects missing sessions, empty questions, and unsupported modes', () => {
  assert.throws(() => createTeachingRequest({ session: null, conceptId: 'concept', mode: 'ask', question: 'Why?' }), TeachingApiError);
  assert.throws(() => createTeachingRequest({ session: { studentId: 'student' }, conceptId: 'concept', mode: 'ask', question: ' ' }), /Enter a question/);
  assert.throws(() => createTeachingRequest({ session: { studentId: 'student' }, conceptId: 'concept', mode: 'invalid', question: 'Why?' }), /Choose explain/);
});

test('client lists documents and sends teaching requests to the configured backend', async () => {
  const calls = [];
  const client = createTeachingClient({
    baseUrl: 'http://127.0.0.1:8000/',
    getSession: () => ({ studentId: 'signed-in-learner', studentName: 'Student' }),
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      return { ok: true, json: async () => url.endsWith('/documents') ? [] : { mode: 'explain', practice_questions: [], sources: [] } };
    },
  });

  assert.deepEqual(await client.listDocuments(), []);
  await client.generate({ conceptId: 'activation_function', mode: 'explain', question: 'Explain this source-grounded lesson.' });
  assert.equal(calls[0].url, 'http://127.0.0.1:8000/documents');
  assert.equal(calls[1].url, 'http://127.0.0.1:8000/teaching/generate');
  assert.equal(JSON.parse(calls[1].options.body).student_id, 'signed-in-learner');
  assert.equal(JSON.parse(calls[1].options.body).mode, 'explain');
  assert.equal('assessment_stage' in JSON.parse(calls[1].options.body), false);
});

test('client uploads a selected PDF as multipart form data', async () => {
  let form;
  let call;
  const client = createTeachingClient({
    baseUrl: 'http://127.0.0.1:8000',
    formDataFactory: () => (form = { append: (...args) => { form.values = args; } }),
    fetchImpl: async (url, options) => {
      call = { url, options };
      return { ok: true, json: async () => ({ document_id: 'a'.repeat(32) }) };
    },
  });
  const file = { name: 'lesson.pdf' };
  await client.uploadDocument(file);
  assert.equal(form.values[0], 'file');
  assert.equal(form.values[1], file);
  assert.equal(call.url, 'http://127.0.0.1:8000/documents/upload');
  assert.equal(call.options.body, form);
});

test('practice assessments keep the signed-in student and selected stage on create', async () => {
  const calls = [];
  const client = createTeachingClient({
    baseUrl: 'http://127.0.0.1:8000',
    getSession: () => ({ studentId: 'signed-in-learner', studentName: 'Student' }),
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      return { ok: true, json: async () => ({ assessment_id: 'a'.repeat(32), questions: [] }) };
    },
  });

  await client.createPracticeAssessment({ conceptId: 'multiplication_by_nine', question: 'Create a test.', assessmentStage: 'diagnostic' });

  assert.equal(calls[0].url, 'http://127.0.0.1:8000/teaching/assessments');
  assert.equal(JSON.parse(calls[0].options.body).mode, 'practice');
  assert.equal(JSON.parse(calls[0].options.body).assessment_stage, 'diagnostic');
  await client.submitPracticeAssessment({
    assessmentId: 'a'.repeat(32),
    answers: [{ question_id: 'b'.repeat(32), answer: '81', used_hint: false }],
  });
  assert.equal(calls[1].url, `http://127.0.0.1:8000/teaching/assessments/${'a'.repeat(32)}/submit`);
  assert.equal(JSON.parse(calls[1].options.body).student_id, 'signed-in-learner');
  assert.equal('correct_answer' in JSON.parse(calls[1].options.body).answers[0], false);
});

test('explain-back submission sends learner text only to the source-grounded backend', async () => {
  let call;
  const client = createTeachingClient({
    baseUrl: 'http://127.0.0.1:8000',
    getSession: () => ({ studentId: 'signed-in-learner' }),
    fetchImpl: async (url, options) => {
      call = { url, options };
      return { ok: true, json: async () => ({ evaluation_score: 0.8, feedback: 'Clear reasoning.' }) };
    },
  });
  const result = await client.submitExplainBack({
    conceptId: 'artificial_neuron',
    question: 'Explain why this method works.',
    documentId: 'a'.repeat(32),
    responseText: 'The method works because the quantities have a fixed relationship.',
  });
  assert.equal(result.evaluation_score, 0.8);
  assert.equal(call.url, 'http://127.0.0.1:8000/teaching/explain-back');
  assert.equal(JSON.parse(call.options.body).student_id, 'signed-in-learner');
  assert.equal(JSON.parse(call.options.body).response_text.startsWith('The method'), true);
});

test('practice submission rejects invalid assessment IDs and missing sessions', async () => {
  const noSession = createTeachingClient({ baseUrl: 'http://127.0.0.1:8000', getSession: () => null });
  assert.throws(() => noSession.submitPracticeAssessment({ assessmentId: 'bad', answers: [] }), /Sign in/);
  const client = createTeachingClient({ baseUrl: 'http://127.0.0.1:8000', getSession: () => ({ studentId: 'student' }) });
  assert.throws(() => client.submitPracticeAssessment({ assessmentId: 'bad', answers: [{ question_id: 'q', answer: '' }] }), /ID is invalid/);
});

test('client surfaces backend and network errors as readable API errors', async () => {
  const rejected = createTeachingClient({
    baseUrl: 'http://127.0.0.1:8000',
    fetchImpl: async () => ({ ok: false, status: 503, json: async () => ({ detail: 'Local Ollama is unavailable.' }) }),
  });
  await assert.rejects(rejected.listDocuments(), /Local Ollama is unavailable/);

  const unavailable = createTeachingClient({ baseUrl: 'http://127.0.0.1:8000', fetchImpl: async () => { throw new Error('socket'); } });
  await assert.rejects(unavailable.listDocuments(), /Could not reach the local tutor backend/);
});

test('client converts an aborted local model request into an actionable timeout error', async () => {
  const client = createTeachingClient({
    baseUrl: 'http://127.0.0.1:8000',
    timeoutMs: 5,
    fetchImpl: (_url, { signal }) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
    }),
  });
  await assert.rejects(client.listDocuments(), /timed out.*Ollama/i);
});
