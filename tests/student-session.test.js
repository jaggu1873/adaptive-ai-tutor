import test from 'node:test';
import assert from 'node:assert/strict';
import {
  STUDENT_SESSION_KEY,
  clearStudentSession,
  getStudentSession,
  saveStudentSession,
  validateStudentDetails,
} from '../src/student-session.js';

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); },
  };
}

test('empty and whitespace-only fields show clear validation errors', () => {
  const result = validateStudentDetails('   ', '');

  assert.equal(result.valid, false);
  assert.equal(result.errors.studentId, 'Enter your Student ID / USN.');
  assert.equal(result.errors.studentName, 'Enter your student name.');
});

test('successful sign-in stores trimmed student details separately from progress', () => {
  const storage = memoryStorage({ adaptiveTutorProgress: 'existing-progress' });
  const session = saveStudentSession('  1AB23CS001  ', '  Harinath  ', storage);

  assert.deepEqual(session, { studentId: '1AB23CS001', studentName: 'Harinath' });
  assert.deepEqual(JSON.parse(storage.getItem(STUDENT_SESSION_KEY)), session);
  assert.equal(storage.getItem('adaptiveTutorProgress'), 'existing-progress');
});

test('refresh restores the saved student session from localStorage', () => {
  const storage = memoryStorage();
  saveStudentSession('1AB23CS001', 'Harinath', storage);

  // A second read against the same storage models the page bootstrap after refresh.
  assert.deepEqual(getStudentSession(storage), { studentId: '1AB23CS001', studentName: 'Harinath' });
});

test('sign out clears only the student session', () => {
  const storage = memoryStorage({
    [STUDENT_SESSION_KEY]: JSON.stringify({ studentId: '1AB23CS001', studentName: 'Harinath' }),
    adaptiveTutorProgress: 'existing-progress',
  });

  clearStudentSession(storage);

  assert.equal(getStudentSession(storage), null);
  assert.equal(storage.getItem('adaptiveTutorProgress'), 'existing-progress');
});

test('invalid or malformed stored sessions are not restored', () => {
  assert.equal(getStudentSession(memoryStorage({ [STUDENT_SESSION_KEY]: '{bad json' })), null);
  assert.equal(getStudentSession(memoryStorage({
    [STUDENT_SESSION_KEY]: JSON.stringify({ studentId: '', studentName: 'Harinath' }),
  })), null);
});
