const STORAGE_KEY = 'adaptiveTutorProgress';

export function emptyProgress() {
  return { lessonIndex: 0, stepIndex: 0, attempts: [], studied: [], hintUses: 0, hintsSinceAttempt: 0 };
}

function validAttempt(attempt) {
  return attempt
    && Number.isInteger(attempt.lessonIndex)
    && attempt.lessonIndex >= 0
    && typeof attempt.correct === 'boolean'
    && typeof attempt.usedHint === 'boolean'
    && typeof attempt.at === 'string'
    && attempt.at.length > 0;
}

function sanitizeProgress(progress) {
  const source = progress && typeof progress === 'object' ? progress : {};
  const attempts = Array.isArray(source.attempts)
    ? source.attempts.filter(validAttempt).slice(-100)
    : [];
  const studied = Array.isArray(source.studied)
    ? [...new Set(source.studied.filter(Number.isInteger).filter(value => value >= 0))]
    : [];

  return {
    lessonIndex: Number.isInteger(source.lessonIndex) && source.lessonIndex >= 0 ? source.lessonIndex : 0,
    stepIndex: Number.isInteger(source.stepIndex) && source.stepIndex >= 0 ? source.stepIndex : 0,
    attempts,
    studied,
    hintUses: Number.isInteger(source.hintUses) && source.hintUses >= 0 ? source.hintUses : 0,
    hintsSinceAttempt: Number.isInteger(source.hintsSinceAttempt) && source.hintsSinceAttempt >= 0
      ? source.hintsSinceAttempt
      : 0,
  };
}

export function loadProgress(storage = globalThis.localStorage) {
  try {
    const value = storage.getItem(STORAGE_KEY);
    if (!value) {
      const legacy = storage.getItem('tutorQuizHistory');
      if (!legacy) return emptyProgress();
      const attempts = JSON.parse(legacy);
      if (!Array.isArray(attempts)) throw new Error('Legacy tutor progress is not a list.');
      return {
        ...emptyProgress(),
        attempts: attempts.filter(item => item
          && Number.isInteger(item.lesson)
          && item.lesson >= 0
          && typeof item.correct === 'boolean'
          && typeof item.at === 'string'
          && item.at.length > 0)
          .slice(-100)
          .map(item => ({ lessonIndex: item.lesson, correct: item.correct, usedHint: false, at: item.at })),
      };
    }
    const parsed = JSON.parse(value);
    if (!parsed || !Array.isArray(parsed.attempts) || !Array.isArray(parsed.studied)) {
      throw new Error('Saved tutor progress has an invalid shape.');
    }
    return sanitizeProgress(parsed);
  } catch (error) {
    console.warn('Could not read saved tutor progress; starting with an empty record.', error);
    return emptyProgress();
  }
}

export function saveProgress(progress, storage = globalThis.localStorage) {
  storage.setItem(STORAGE_KEY, JSON.stringify(sanitizeProgress(progress)));
}

export function recordAttempt(progress, lessonIndex, correct, usedHint = false) {
  const attempts = [...progress.attempts, { lessonIndex, correct, usedHint, at: new Date().toISOString() }].slice(-100);
  const studied = progress.studied.includes(lessonIndex) ? progress.studied : [...progress.studied, lessonIndex];
  return { ...progress, attempts, studied, hintsSinceAttempt: 0 };
}

export function recordHintUse(progress) {
  return {
    ...progress,
    hintUses: (progress.hintUses || 0) + 1,
    hintsSinceAttempt: (progress.hintsSinceAttempt || 0) + 1,
  };
}

export function estimateMasteryFromHistory(progress, lessonIndex) {
  const relevant = progress.attempts.filter(attempt => attempt.lessonIndex === lessonIndex);
  if (!relevant.length) return { available: false, attempts: 0, accuracy: null };
  return {
    available: true,
    attempts: relevant.length,
    accuracy: relevant.filter(attempt => attempt.correct).length / relevant.length,
  };
}
