import { getStudentSession } from './student-session.js';

const TEACHING_MODES = new Set(['explain', 'ask', 'practice']);

export class TeachingApiError extends Error {
  constructor(message, status = null) {
    super(message);
    this.name = 'TeachingApiError';
    this.status = status;
  }
}

export function createTeachingRequest({ session, conceptId, mode, question, documentId = null, questionCount = 3 }) {
  if (!session?.studentId) throw new TeachingApiError('Sign in before using the local AI tutor.');
  if (typeof conceptId !== 'string' || !conceptId.trim()) {
    throw new TeachingApiError('Choose a lesson concept before requesting AI teaching.');
  }
  if (!TEACHING_MODES.has(mode)) throw new TeachingApiError('Choose explain, ask, or practice mode.');
  if (typeof question !== 'string' || !question.trim()) {
    throw new TeachingApiError('Enter a question or topic for the local AI tutor.');
  }
  if (question.trim().length > 2000) throw new TeachingApiError('Keep the question to 2,000 characters or fewer.');
  if (conceptId.trim().length > 128) throw new TeachingApiError('The lesson concept ID is too long.');
  if (!Number.isInteger(questionCount) || questionCount < 1 || questionCount > 10) {
    throw new TeachingApiError('Choose between 1 and 10 practice questions.');
  }

  const request = {
    student_id: session.studentId,
    concept_id: conceptId.trim(),
    mode,
    question: question.trim(),
    top_k: 5,
    practice_question_count: questionCount,
  };
  if (documentId) request.document_id = documentId;
  return request;
}

async function readResponse(response) {
  let data;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const detail = typeof data?.detail === 'string'
      ? data.detail
      : Array.isArray(data?.detail)
        ? data.detail.map((item) => {
          const field = Array.isArray(item.loc) ? item.loc.at(-1) : 'request';
          return `${field}: ${item.msg || 'invalid value'}`;
        }).join('; ')
        : `The local tutor backend returned HTTP ${response.status}.`;
    throw new TeachingApiError(detail, response.status);
  }
  return data;
}

export function createTeachingClient({
  baseUrl,
  fetchImpl = globalThis.fetch,
  getSession = getStudentSession,
  formDataFactory = () => new FormData(),
  timeoutMs = 180_000,
} = {}) {
  const apiBaseUrl = typeof baseUrl === 'string' ? baseUrl.replace(/\/+$/, '') : '';

  async function request(path, options) {
    if (!apiBaseUrl) throw new TeachingApiError('The local tutor API base URL is not configured.');
    if (typeof fetchImpl !== 'function') throw new TeachingApiError('This browser does not support network requests.');
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const timeoutId = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
      return await readResponse(await fetchImpl(`${apiBaseUrl}${path}`, {
        ...options,
        ...(controller ? { signal: controller.signal } : {}),
      }));
    } catch (error) {
      if (error instanceof TeachingApiError) throw error;
      if (controller?.signal.aborted) {
        throw new TeachingApiError('The local tutor request timed out. Check that Ollama is responsive, then try again.', 408);
      }
      throw new TeachingApiError('Could not reach the local tutor backend. Check that it is running and allows this frontend origin.');
    } finally {
      if (timeoutId !== null) clearTimeout(timeoutId);
    }
  }

  return {
    checkHealth() {
      return request('/health', { method: 'GET' });
    },
    listDocuments() {
      return request('/documents', { method: 'GET' });
    },
    async uploadDocument(file) {
      if (!file) throw new TeachingApiError('Choose a PDF file to upload.');
      const form = formDataFactory();
      form.append('file', file, file.name);
      return request('/documents/upload', { method: 'POST', body: form });
    },
    generate({ conceptId, mode, question, documentId = null }) {
      let session;
      try {
        session = getSession();
      } catch {
        session = null;
      }
      const payload = createTeachingRequest({ session, conceptId, mode, question, documentId });
      return request('/teaching/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    },
    createPracticeAssessment({ conceptId, question, documentId = null, assessmentStage = 'practice', questionCount = 3 }) {
      let session;
      try {
        session = getSession();
      } catch {
        session = null;
      }
      const payload = createTeachingRequest({ session, conceptId, mode: 'practice', question, documentId, questionCount });
      payload.assessment_stage = assessmentStage;
      return request('/teaching/assessments', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    },
    getAssessmentEligibility({ conceptId }) {
      let session;
      try {
        session = getSession();
      } catch {
        session = null;
      }
      if (!session?.studentId) throw new TeachingApiError('Sign in before checking assessment availability.');
      if (typeof conceptId !== 'string' || !conceptId.trim()) {
        throw new TeachingApiError('Choose a topic or concept first.');
      }
      const query = new URLSearchParams({
        student_id: session.studentId,
        concept_id: conceptId.trim(),
      });
      return request(`/teaching/assessments/eligibility?${query.toString()}`, { method: 'GET' });
    },
    submitPracticeAssessment({ assessmentId, answers }) {
      let session;
      try {
        session = getSession();
      } catch {
        session = null;
      }
      if (!session?.studentId) throw new TeachingApiError('Sign in before submitting this practice test.');
      if (typeof assessmentId !== 'string' || !/^[0-9a-f]{32}$/.test(assessmentId)) {
        throw new TeachingApiError('This practice test ID is invalid. Generate a new test and try again.');
      }
      if (!Array.isArray(answers) || answers.length < 1 || answers.length > 10) {
        throw new TeachingApiError('Submit an answer for each practice question.');
      }
      return request(`/teaching/assessments/${assessmentId}/submit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ student_id: session.studentId, answers }),
      });
    },
    startPracticeQuestion({ assessmentId, questionId }) {
      let session;
      try { session = getSession(); } catch { session = null; }
      if (!session?.studentId) throw new TeachingApiError('Sign in before starting a practice question.');
      if (!/^[0-9a-f]{32}$/.test(assessmentId || '') || !/^[0-9a-f]{32}$/.test(questionId || '')) {
        throw new TeachingApiError('This practice question ID is invalid. Generate a new test and try again.');
      }
      return request(`/teaching/assessments/${assessmentId}/questions/${questionId}/start`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ student_id: session.studentId }),
      });
    },
    requestPracticeHint({ assessmentId, questionId }) {
      let session;
      try { session = getSession(); } catch { session = null; }
      if (!session?.studentId) throw new TeachingApiError('Sign in before requesting a practice hint.');
      if (!/^[0-9a-f]{32}$/.test(assessmentId || '') || !/^[0-9a-f]{32}$/.test(questionId || '')) {
        throw new TeachingApiError('This practice question ID is invalid. Generate a new test and try again.');
      }
      return request(`/teaching/assessments/${assessmentId}/questions/${questionId}/hints`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ student_id: session.studentId }),
      });
    },
    submitPracticeAttempt({ assessmentId, questionId, answer, confidence }) {
      let session;
      try { session = getSession(); } catch { session = null; }
      if (!session?.studentId) throw new TeachingApiError('Sign in before submitting an answer.');
      if (!/^[0-9a-f]{32}$/.test(assessmentId || '') || !/^[0-9a-f]{32}$/.test(questionId || '')) {
        throw new TeachingApiError('This practice question ID is invalid. Generate a new test and try again.');
      }
      if (typeof answer !== 'string' || !answer.trim()) throw new TeachingApiError('Enter an answer before checking it.');
      if (typeof confidence !== 'number' || !Number.isFinite(confidence) || confidence < 0 || confidence > 100) {
        throw new TeachingApiError('Choose a confidence level from 0 to 100.');
      }
      return request(`/teaching/assessments/${assessmentId}/questions/${questionId}/attempts`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ student_id: session.studentId, answer: answer.trim(), confidence }),
      });
    },
    submitExplainBack({ conceptId, question, documentId, responseText }) {
      let session;
      try { session = getSession(); } catch { session = null; }
      if (!session?.studentId) throw new TeachingApiError('Sign in before submitting an explanation.');
      if (typeof documentId !== 'string' || !/^[0-9a-f]{32}$/.test(documentId)) {
        throw new TeachingApiError('Choose the indexed lesson source before submitting an explanation.');
      }
      if (typeof responseText !== 'string' || responseText.trim().length < 10 || responseText.trim().length > 2000) {
        throw new TeachingApiError('Write an explanation between 10 and 2,000 characters.');
      }
      return request('/teaching/explain-back', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ student_id: session.studentId, concept_id: conceptId, question, document_id: documentId, response_text: responseText.trim() }),
      });
    },
    async getLearnerEvidence({ conceptId }) {
      let session;
      try { session = getSession(); } catch { session = null; }
      if (!session?.studentId) throw new TeachingApiError('Sign in to view learner evidence.');
      if (typeof conceptId !== 'string' || !conceptId.trim()) throw new TeachingApiError('Choose a concept first.');
      const evidence = await request(
        `/learners/${encodeURIComponent(session.studentId)}/concepts/${encodeURIComponent(conceptId.trim())}/evidence`,
        { method: 'GET' },
      );
      if (!evidence.recommendation_payload) return { ...evidence, recommendation: null };
      const recommendation = await request('/recommend', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(evidence.recommendation_payload),
      });
      return { ...evidence, recommendation };
    },
  };
}
