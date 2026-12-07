export const STUDENT_SESSION_KEY = 'adaptiveTutorStudentSession';

const MAX_STUDENT_ID_LENGTH = 128;
const MAX_STUDENT_NAME_LENGTH = 100;

export function validateStudentDetails(studentId, studentName) {
  const id = typeof studentId === 'string' ? studentId.trim() : '';
  const name = typeof studentName === 'string' ? studentName.trim() : '';
  const errors = {};

  if (!id) errors.studentId = 'Enter your Student ID / USN.';
  else if (id.length > MAX_STUDENT_ID_LENGTH) errors.studentId = 'Student ID / USN must be 128 characters or fewer.';

  if (!name) errors.studentName = 'Enter your student name.';
  else if (name.length > MAX_STUDENT_NAME_LENGTH) errors.studentName = 'Student Name must be 100 characters or fewer.';

  return { valid: Object.keys(errors).length === 0, errors, studentId: id, studentName: name };
}

export function saveStudentSession(studentId, studentName, storage = globalThis.localStorage) {
  const validation = validateStudentDetails(studentId, studentName);
  if (!validation.valid) {
    const error = new Error('Student details are invalid.');
    error.validationErrors = validation.errors;
    throw error;
  }

  const session = { studentId: validation.studentId, studentName: validation.studentName };
  storage.setItem(STUDENT_SESSION_KEY, JSON.stringify(session));
  return session;
}

export function getStudentSession(storage) {
  try {
    const raw = (storage ?? globalThis.localStorage).getItem(STUDENT_SESSION_KEY);
    if (!raw) return null;

    const session = JSON.parse(raw);
    const validation = validateStudentDetails(session?.studentId, session?.studentName);
    return validation.valid
      ? { studentId: validation.studentId, studentName: validation.studentName }
      : null;
  } catch {
    return null;
  }
}

export function clearStudentSession(storage) {
  (storage ?? globalThis.localStorage).removeItem(STUDENT_SESSION_KEY);
}
