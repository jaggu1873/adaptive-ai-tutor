const STAGE_LABELS = {
  practice: 'Practice what I learned',
  diagnostic: 'Check what I already know',
  transfer: 'Try a new challenge',
  delayed: 'Test my memory later',
};

const CONFIDENCE_OPTIONS = [
  { value: 0, label: 'Not sure', short: '0%' },
  { value: 25, label: 'Unsure', short: '25%' },
  { value: 50, label: 'Somewhat sure', short: '50%' },
  { value: 75, label: 'Confident', short: '75%' },
  { value: 100, label: 'Very confident', short: '100%' },
];

const HINT_TIER_TITLES = [
  'Clue 1 · Gentle nudge',
  'Clue 2 · Useful method or rule',
  'Clue 3 · Guided step',
];

export function validateNumericInput(rawValue, answerKind = 'numeric') {
  const value = String(rawValue ?? '').trim();
  if (!value) return { valid: false, reason: 'Enter a number before checking your answer.' };
  const pattern = answerKind === 'calculation'
    ? /^[+\-*/().\d\s×÷]+$/
    : /^[+\-*/().\d\s]+$/;
  if (!pattern.test(value) || !/\d/.test(value)) {
    return {
      valid: false,
      reason: 'Use numbers only (integers, negatives like -4, decimals like 2.5, or fractions like 7/2).',
    };
  }
  return { valid: true, value };
}

export function resolveExplainBackDocumentId({ selectedDocumentId, questions = [], documents = [] }) {
  if (selectedDocumentId && /^[0-9a-f]{32}$/.test(selectedDocumentId)) {
    return selectedDocumentId;
  }
  const refs = questions.flatMap((q) => q.source_references || []);
  for (const doc of documents) {
    if (refs.some((ref) => ref.includes(doc.filename))) {
      return doc.document_id;
    }
  }
  return documents[0]?.document_id || null;
}

export function createPracticeController({
  teachingClient,
  sendLearnerEvent,
  conceptIdForQuestion,
  getActiveLesson,
  getDocuments,
  onNavigateView,
  onRefreshProgress,
}) {
  const $ = (id) => document.getElementById(id);

  let selectedStage = 'practice';
  let selectedQuestionCount = 3;
  let customCountMode = false;
  let practiceTestState = null;
  let eligibilityTimer = null;
  let lastEligibility = null;

  function setStage(stage) {
    selectedStage = stage;
    const select = $('assessment-stage');
    if (select) select.value = stage;
    document.querySelectorAll('#activity-cards-grid .activity-card').forEach((card) => {
      const active = card.dataset.stage === stage;
      card.classList.toggle('active', active);
      card.setAttribute('aria-checked', String(active));
    });
    updateDelayedNotice();
  }

  function currentTopicText() {
    const typed = $('practice-topic')?.value.trim() || '';
    if (typed) return typed;
    const active = getActiveLesson?.();
    return active?.title || 'the active source-grounded lesson';
  }

  function updateDelayedNotice() {
    const status = $('practice-status');
    if (!status) return;
    if (selectedStage === 'delayed' && lastEligibility && !lastEligibility.delayed_available) {
      status.textContent = lastEligibility.delayed_reason;
      status.classList.remove('is-error');
    }
  }

  async function refreshEligibility() {
    const badge = $('delayed-eligibility-badge');
    const reasonEl = $('delayed-eligibility-reason');
    if (!badge || !reasonEl) return;
    const topic = currentTopicText();
    const conceptId = conceptIdForQuestion(topic);
    badge.textContent = 'Checking…';
    badge.className = 'availability-pill is-checking';
    try {
      const result = await teachingClient.getAssessmentEligibility({ conceptId });
      lastEligibility = result;
      if (result.delayed_available) {
        badge.textContent = 'Available now';
        badge.className = 'availability-pill is-ready';
        reasonEl.textContent = result.delayed_reason;
      } else if (result.prior_practice_count > 0) {
        badge.textContent = 'Cooling down';
        badge.className = 'availability-pill is-locked';
        reasonEl.textContent = result.delayed_reason;
      } else {
        badge.textContent = 'Locked';
        badge.className = 'availability-pill is-locked';
        reasonEl.textContent = result.delayed_reason;
      }
      updateDelayedNotice();
    } catch {
      lastEligibility = null;
      badge.textContent = '24h after practice';
      badge.className = 'availability-pill is-locked';
      reasonEl.textContent = 'Unlocks 24 hours after a completed practice session on this topic.';
    }
  }

  function scheduleEligibilityCheck() {
    if (eligibilityTimer) clearTimeout(eligibilityTimer);
    eligibilityTimer = setTimeout(() => {
      void refreshEligibility();
    }, 260);
  }

  function syncQuestionCountUi() {
    document.querySelectorAll('#question-count-selector .count-pill').forEach((pill) => {
      const value = pill.dataset.count;
      const isActive = customCountMode ? value === 'custom' : Number(value) === selectedQuestionCount;
      pill.classList.toggle('active', isActive);
      pill.setAttribute('aria-checked', String(isActive));
    });
    const customRow = $('custom-count-row');
    if (customRow) customRow.hidden = !customCountMode;
  }

  function effectiveQuestionCount() {
    if (!customCountMode) return selectedQuestionCount;
    const raw = Number($('custom-question-count')?.value);
    if (!Number.isInteger(raw) || raw < 1 || raw > 10) return null;
    return raw;
  }

  function showPracticePane(pane) {
    $('practice-setup-stage').hidden = pane !== 'setup';
    $('practice-session-stage').hidden = pane !== 'session';
    $('practice-results-stage').hidden = pane !== 'results';
  }

  function bindSetupEvents() {
    document.querySelectorAll('#activity-cards-grid .activity-card').forEach((card) => {
      card.addEventListener('click', () => {
        setStage(card.dataset.stage || 'practice');
      });
    });

    $('assessment-stage')?.addEventListener('change', (event) => {
      setStage(event.target.value);
    });

    document.querySelectorAll('#question-count-selector .count-pill').forEach((pill) => {
      pill.addEventListener('click', () => {
        const val = pill.dataset.count;
        if (val === 'custom') {
          customCountMode = true;
          syncQuestionCountUi();
          $('custom-question-count')?.focus();
        } else {
          customCountMode = false;
          selectedQuestionCount = Number(val);
          syncQuestionCountUi();
        }
      });
    });

    $('practice-topic')?.addEventListener('input', scheduleEligibilityCheck);

    $('start-practice-test')?.addEventListener('click', async () => {
      const button = $('start-practice-test');
      const status = $('practice-status');
      const count = effectiveQuestionCount();
      if (count === null) {
        status.textContent = 'Enter a custom question count between 1 and 10.';
        status.classList.add('is-error');
        $('custom-question-count')?.focus();
        return;
      }

      const topic = currentTopicText();
      const assessmentStage = $('assessment-stage')?.value || selectedStage;
      const conceptId = conceptIdForQuestion(topic);
      status.classList.remove('is-error');
      button.disabled = true;
      button.textContent = 'Preparing questions…';
      status.textContent = `Retrieving indexed material and generating ${count} verified question${count === 1 ? '' : 's'}…`;

      try {
        const assessment = await teachingClient.createPracticeAssessment({
          conceptId,
          question: `Create a practice set of ${count} questions about ${topic.slice(0, 1850)}.`,
          documentId: $('practice-source-select')?.value || null,
          assessmentStage,
          questionCount: count,
        });

        if (!/^[0-9a-f]{32}$/.test(assessment.assessment_id || '')) {
          throw new Error('The backend returned an invalid assessment ID.');
        }
        if (!Array.isArray(assessment.questions) || assessment.questions.length < 1 || assessment.questions.length > 10) {
          throw new Error('The backend did not return a valid set of practice questions.');
        }

        const questionIds = new Set();
        for (const item of assessment.questions) {
          if (
            !/^[0-9a-f]{32}$/.test(item.question_id || '') ||
            questionIds.has(item.question_id) ||
            typeof item.question !== 'string' ||
            !item.question.trim() ||
            !['multiple_choice', 'numeric', 'calculation', 'short_text', 'conceptual'].includes(item.answer_kind)
          ) {
            throw new Error('The backend returned an invalid practice question.');
          }
          questionIds.add(item.question_id);
          if (['answer', 'correct_answer', 'explanation', 'is_correct'].some((k) => Object.hasOwn(item, k))) {
            throw new Error('The backend included grading details before submission. This session was blocked.');
          }
          if (item.answer_kind === 'multiple_choice' && (!Array.isArray(item.options) || item.options.length < 2)) {
            throw new Error('A multiple-choice question has no valid options.');
          }
        }

        const countWarning = assessment.questions.length !== count
          ? `Requested ${count} questions, and received ${assessment.questions.length} verified questions from the source.`
          : '';

        practiceTestState = {
          assessment,
          topic,
          requestedCount: count,
          countWarning,
          documentId: $('practice-source-select')?.value || null,
          index: 0,
          answers: new Map(),
          confidences: new Map(),
          hints: new Map(),
          hintTexts: new Map(),
          attempts: new Map(),
          completedQuestions: new Map(),
          started: new Map(),
          changedQuestions: new Set(),
          showKeypad: false,
          completionSummary: null,
          result: null,
          resultFilter: 'all',
        };

        showPracticePane('session');
        renderSession();
        status.textContent = `${assessment.questions.length} question${assessment.questions.length === 1 ? '' : 's'} ready. Answers stay hidden until submitted.`;
      } catch (error) {
        status.classList.add('is-error');
        status.textContent = `Could not start session: ${error.message}`;
      } finally {
        button.disabled = false;
        button.textContent = 'Start learning activity';
      }
    });
  }

  function buildAnswerControl(question, state, onChange) {
    const wrapper = document.createElement('div');
    wrapper.className = 'answer-control-wrap';
    const currentValue = state.answers.get(question.question_id) || '';
    const isCompleted = state.completedQuestions.has(question.question_id);
    const kind = question.answer_kind;

    if (kind === 'multiple_choice' && question.options?.length) {
      const group = document.createElement('div');
      group.className = 'mc-options-grid';
      group.setAttribute('role', 'radiogroup');
      group.setAttribute('aria-label', 'Answer choices');
      const letters = ['A', 'B', 'C', 'D', 'E', 'F'];

      question.options.forEach((option, idx) => {
        const card = document.createElement('button');
        card.type = 'button';
        card.className = 'mc-option-card';
        card.setAttribute('role', 'radio');
        const selected = currentValue === option;
        card.classList.toggle('is-selected', selected);
        card.setAttribute('aria-checked', String(selected));
        card.disabled = isCompleted;

        const keyBadge = document.createElement('span');
        keyBadge.className = 'mc-option-key';
        keyBadge.textContent = letters[idx] || String(idx + 1);

        const labelText = document.createElement('span');
        labelText.className = 'mc-option-text';
        labelText.textContent = option;

        card.append(keyBadge, labelText);
        card.addEventListener('click', () => {
          if (isCompleted) return;
          group.querySelectorAll('.mc-option-card').forEach((c) => {
            c.classList.remove('is-selected');
            c.setAttribute('aria-checked', 'false');
          });
          card.classList.add('is-selected');
          card.setAttribute('aria-checked', 'true');
          onChange(option);
        });
        group.append(card);
      });
      wrapper.append(group);
      return {
        element: wrapper,
        getValue: () => state.answers.get(question.question_id) || '',
        focus: () => group.querySelector('.mc-option-card')?.focus(),
      };
    }

    if (kind === 'numeric' || kind === 'calculation') {
      const label = document.createElement('label');
      label.className = 'field-label';
      label.htmlFor = 'practice-answer-input';
      label.textContent = 'Enter your numerical answer';

      const inputRow = document.createElement('div');
      inputRow.className = 'numeric-input-row';

      const input = document.createElement('input');
      input.id = 'practice-answer-input';
      input.className = 'numeric-answer-input';
      input.type = 'text';
      input.inputMode = 'decimal';
      input.autocomplete = 'off';
      input.maxLength = 120;
      input.placeholder = kind === 'calculation' ? 'e.g. 333 or -12' : 'e.g. 24';
      input.value = currentValue;
      input.disabled = isCompleted;

      const formatHint = document.createElement('p');
      formatHint.className = 'field-helper-text';
      formatHint.textContent = 'Accepts integers, decimals, negative values, or simple fractions like 7/2.';

      const keypadToggle = document.createElement('button');
      keypadToggle.type = 'button';
      keypadToggle.className = 'secondary-button compact-button keypad-toggle-btn';
      keypadToggle.textContent = state.showKeypad ? 'Hide keypad' : 'Number pad';
      keypadToggle.disabled = isCompleted;

      const keypad = document.createElement('div');
      keypad.className = 'numeric-keypad';
      keypad.hidden = !state.showKeypad || isCompleted;

      const keys = ['7', '8', '9', '⌫', '4', '5', '6', '-', '1', '2', '3', '.', '0', '/', 'C'];
      for (const k of keys) {
        const keyBtn = document.createElement('button');
        keyBtn.type = 'button';
        keyBtn.className = 'keypad-key';
        keyBtn.textContent = k;
        keyBtn.addEventListener('click', () => {
          if (isCompleted) return;
          let nextVal = input.value;
          if (k === '⌫') nextVal = nextVal.slice(0, -1);
          else if (k === 'C') nextVal = '';
          else nextVal += k;
          input.value = nextVal;
          onChange(nextVal);
          input.focus();
        });
        keypad.append(keyBtn);
      }

      keypadToggle.addEventListener('click', () => {
        state.showKeypad = !state.showKeypad;
        keypad.hidden = !state.showKeypad;
        keypadToggle.textContent = state.showKeypad ? 'Hide keypad' : 'Number pad';
      });

      input.addEventListener('input', () => {
        const val = input.value;
        if (val && !/^[+\-*/().\d\s×÷]*$/.test(val)) {
          formatHint.textContent = 'Only digits, decimals, negative sign, or arithmetic symbols are valid here.';
          formatHint.classList.add('is-error');
        } else {
          formatHint.textContent = 'Accepts integers, decimals, negative values, or simple fractions like 7/2.';
          formatHint.classList.remove('is-error');
        }
        onChange(val);
      });

      inputRow.append(input, keypadToggle);
      wrapper.append(label, inputRow, formatHint, keypad);
      return {
        element: wrapper,
        getValue: () => input.value,
        focus: () => input.focus(),
      };
    }

    const label = document.createElement('label');
    label.className = 'field-label';
    label.htmlFor = 'practice-answer-input';
    label.textContent = 'Write your answer in your own words';

    const textarea = document.createElement('textarea');
    textarea.id = 'practice-answer-input';
    textarea.className = 'conceptual-answer-input';
    textarea.rows = 4;
    textarea.maxLength = 2000;
    textarea.autocomplete = 'off';
    textarea.placeholder = 'Write a clear, concise answer grounded in the lesson material…';
    textarea.value = currentValue;
    textarea.disabled = isCompleted;

    const charCount = document.createElement('div');
    charCount.className = 'char-counter-row';
    charCount.innerHTML = `<span>Be concise and specific</span><span>${currentValue.length} / 2000</span>`;

    textarea.addEventListener('input', () => {
      charCount.lastElementChild.textContent = `${textarea.value.length} / 2000`;
      onChange(textarea.value);
    });

    wrapper.append(label, textarea, charCount);
    return {
      element: wrapper,
      getValue: () => textarea.value,
      focus: () => textarea.focus(),
    };
  }

  function renderSession() {
    const state = practiceTestState;
    if (!state) return;
    const container = $('practice-session-stage');
    container.replaceChildren();

    const questions = state.assessment.questions;
    const question = questions[state.index];
    if (!state.started.has(question.question_id)) {
      state.started.set(
        question.question_id,
        teachingClient.startPracticeQuestion({
          assessmentId: state.assessment.assessment_id,
          questionId: question.question_id,
        }),
      );
    }

    // Header + Question Stepper
    const header = document.createElement('header');
    header.className = 'session-topbar panel';

    const titleWrap = document.createElement('div');
    titleWrap.className = 'session-title-wrap';
    const stagePill = document.createElement('span');
    stagePill.className = 'stage-badge';
    stagePill.textContent = STAGE_LABELS[question.question_type] || 'Practice';
    const title = document.createElement('h2');
    title.textContent = state.topic;
    titleWrap.append(stagePill, title);

    const exitBtn = document.createElement('button');
    exitBtn.type = 'button';
    exitBtn.className = 'secondary-button compact-button';
    exitBtn.textContent = 'Exit session';
    exitBtn.addEventListener('click', () => {
      const hasProgress = [...state.answers.values()].some((v) => v.trim()) || state.attempts.size > 0;
      if (hasProgress && !window.confirm('Leave this session? Unfinished questions will not be scored.')) return;
      void sendLearnerEvent({ eventType: 'test_abandoned', conceptId: state.assessment.concept_id });
      practiceTestState = null;
      showPracticePane('setup');
      void refreshEligibility();
    });

    const stepper = document.createElement('div');
    stepper.className = 'question-stepper';
    stepper.setAttribute('aria-label', 'Questions in this set');
    questions.forEach((item, idx) => {
      const pill = document.createElement('button');
      pill.type = 'button';
      pill.className = 'stepper-pill';
      const done = state.completedQuestions.get(item.question_id);
      const attempt = state.attempts.get(item.question_id);
      if (idx === state.index) pill.classList.add('is-current');
      if (done) pill.classList.add(done.correct ? 'is-correct' : 'is-incorrect');
      else if (attempt?.retry_available) pill.classList.add('is-retry');
      pill.textContent = String(idx + 1);
      pill.setAttribute('aria-label', `Question ${idx + 1}${done ? (done.correct ? ', correct' : ', reviewed') : attempt?.retry_available ? ', retry needed' : ''}`);
      pill.addEventListener('click', () => {
        if (idx === state.index) return;
        state.index = idx;
        void sendLearnerEvent({
          eventType: 'question_revisited',
          conceptId: state.assessment.concept_id,
          questionId: item.question_id,
          attemptNumber: (state.attempts.get(item.question_id)?.attempt_number || 0) + 1,
        });
        renderSession();
      });
      stepper.append(pill);
    });

    const headerTop = document.createElement('div');
    headerTop.className = 'session-topbar-row';
    headerTop.append(titleWrap, exitBtn);
    header.append(headerTop, stepper);
    container.append(header);

    // Generation disclosure banner (deterministic Python or fallback or count note)
    const genMode = state.assessment.generation_mode;
    if (genMode === 'deterministic_python' || genMode === 'deterministic_python_fallback' || state.countWarning) {
      const disclosure = document.createElement('div');
      disclosure.className = 'disclosure-banner';
      disclosure.textContent = state.countWarning || state.assessment.evaluation_note;
      container.append(disclosure);
    }

    // Focused Question Card
    const card = document.createElement('article');
    card.className = 'panel question-focus-card';

    const metaRow = document.createElement('div');
    metaRow.className = 'question-meta-row';
    const qCounter = document.createElement('span');
    qCounter.className = 'question-counter';
    qCounter.textContent = `Question ${state.index + 1} of ${questions.length}`;

    const attemptState = state.attempts.get(question.question_id);
    const completed = state.completedQuestions.get(question.question_id);
    const attemptBadge = document.createElement('span');
    attemptBadge.className = 'attempt-stage-pill';
    if (completed) {
      attemptBadge.classList.add(completed.correct ? 'is-success' : 'is-review');
      attemptBadge.textContent = completed.correct
        ? (completed.attempt_number === 2 ? 'Recovered on retry' : 'Answered correctly')
        : 'Reviewed';
    } else if (attemptState?.retry_available) {
      attemptBadge.classList.add('is-retry');
      attemptBadge.textContent = 'Attempt 2 · Independent Retry';
    } else {
      attemptBadge.textContent = 'Attempt 1';
    }

    const sourceBadge = document.createElement('span');
    sourceBadge.className = 'question-source-pill';
    sourceBadge.textContent = question.source_references?.length
      ? question.source_references.join(' · ')
      : 'Indexed course material';

    metaRow.append(qCounter, attemptBadge, sourceBadge);

    const promptHeading = document.createElement('h3');
    promptHeading.className = 'practice-question-prompt';
    promptHeading.textContent = question.question;

    // Answer input
    const priorStored = state.answers.get(question.question_id) || '';
    let hasEntered = Boolean(priorStored.trim());
    const answerControl = buildAnswerControl(question, state, (nextVal) => {
      const prev = state.answers.get(question.question_id) || '';
      state.answers.set(question.question_id, nextVal);
      if (!state.changedQuestions.has(question.question_id) && hasEntered && prev !== nextVal) {
        state.changedQuestions.add(question.question_id);
        void sendLearnerEvent({
          eventType: 'answer_changed',
          conceptId: state.assessment.concept_id,
          questionId: question.question_id,
          attemptNumber: attemptState?.retry_available ? 2 : 1,
        });
      }
      if (nextVal.trim()) hasEntered = true;
    });

    // Confidence Horizontal Scale (NEVER auto-assigned)
    const confidenceBlock = document.createElement('div');
    confidenceBlock.className = 'confidence-block';
    const confHeader = document.createElement('div');
    confHeader.className = 'confidence-header';
    const confLabel = document.createElement('span');
    confLabel.className = 'field-label';
    confLabel.id = 'confidence-scale-label';
    confLabel.textContent = attemptState?.retry_available && !completed
      ? 'How confident are you in your retry?'
      : 'How confident are you in this answer?';
    const confValuePill = document.createElement('span');
    confValuePill.className = 'confidence-selected-pill';
    const currentConfidence = state.confidences.has(question.question_id)
      ? state.confidences.get(question.question_id)
      : null;
    confValuePill.textContent = currentConfidence === null
      ? 'Select a level'
      : `${currentConfidence}% · ${CONFIDENCE_OPTIONS.find((o) => o.value === currentConfidence)?.label || ''}`;
    confHeader.append(confLabel, confValuePill);

    const confGroup = document.createElement('div');
    confGroup.className = 'confidence-scale';
    confGroup.setAttribute('role', 'radiogroup');
    confGroup.setAttribute('aria-labelledby', 'confidence-scale-label');
    CONFIDENCE_OPTIONS.forEach((opt) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'confidence-segment';
      const selected = currentConfidence === opt.value;
      btn.classList.toggle('active', selected);
      btn.setAttribute('role', 'radio');
      btn.setAttribute('aria-checked', String(selected));
      btn.disabled = Boolean(completed);
      btn.innerHTML = `<strong>${opt.short}</strong><span>${opt.label}</span>`;
      btn.addEventListener('click', () => {
        if (completed) return;
        state.confidences.set(question.question_id, opt.value);
        confGroup.querySelectorAll('.confidence-segment').forEach((seg) => {
          seg.classList.remove('active');
          seg.setAttribute('aria-checked', 'false');
        });
        btn.classList.add('active');
        btn.setAttribute('aria-checked', 'true');
        confValuePill.textContent = `${opt.short} · ${opt.label}`;
      });
      confGroup.append(btn);
    });
    confidenceBlock.append(confHeader, confGroup);

    // Progressive Hints Panel
    const hintSection = document.createElement('section');
    hintSection.className = 'hint-panel';
    const usedHints = state.hints.get(question.question_id) || 0;
    const savedHintTexts = state.hintTexts.get(question.question_id) || [];

    if (question.question_type !== 'practice') {
      hintSection.classList.add('is-disabled');
      const info = document.createElement('p');
      info.className = 'hint-disabled-note';
      info.textContent = 'Clues are paused during this assessment mode so we can measure independent recall.';
      hintSection.append(info);
    } else {
      const hintHead = document.createElement('div');
      hintHead.className = 'hint-panel-header';
      const hintTitleGroup = document.createElement('div');
      hintTitleGroup.innerHTML = '<strong>Need a clue?</strong><span>Reveal one helpful step at a time without giving away the answer.</span>';

      const hintBtn = document.createElement('button');
      hintBtn.type = 'button';
      hintBtn.className = 'secondary-button compact-button';
      const remaining = Math.max(0, question.hints_available - usedHints);
      hintBtn.textContent = remaining > 0 ? `Get clue ${usedHints + 1} (${remaining} left)` : 'All clues shown';
      hintBtn.disabled = remaining === 0 || Boolean(completed);

      const hintList = document.createElement('div');
      hintList.className = 'hint-cards-list';
      const renderHints = () => {
        hintList.replaceChildren();
        const items = state.hintTexts.get(question.question_id) || [];
        items.forEach((h) => {
          const itemCard = document.createElement('div');
          itemCard.className = 'hint-card-item';
          const tier = document.createElement('span');
          tier.className = 'hint-tier-label';
          tier.textContent = HINT_TIER_TITLES[h.level - 1] || `Clue ${h.level}`;
          const text = document.createElement('p');
          text.textContent = h.text;
          itemCard.append(tier, text);
          hintList.append(itemCard);
        });
      };
      renderHints();

      const hintError = document.createElement('p');
      hintError.className = 'field-error';
      hintError.hidden = true;

      hintBtn.addEventListener('click', async () => {
        hintBtn.disabled = true;
        hintBtn.textContent = 'Loading clue…';
        hintError.hidden = true;
        try {
          await state.started.get(question.question_id);
          const response = await teachingClient.requestPracticeHint({
            assessmentId: state.assessment.assessment_id,
            questionId: question.question_id,
          });
          state.hints.set(question.question_id, response.hint_level);
          const list = state.hintTexts.get(question.question_id) || [];
          list.push({ level: response.hint_level, text: response.hint });
          state.hintTexts.set(question.question_id, list);
          renderHints();
          hintBtn.textContent = response.hints_remaining > 0
            ? `Get clue ${response.hint_level + 1} (${response.hints_remaining} left)`
            : 'All clues shown';
          hintBtn.disabled = response.hints_remaining === 0 || Boolean(completed);
        } catch (error) {
          hintBtn.disabled = false;
          const nowUsed = state.hints.get(question.question_id) || 0;
          const left = Math.max(0, question.hints_available - nowUsed);
          hintBtn.textContent = left > 0 ? `Get clue ${nowUsed + 1} (${left} left)` : 'All clues shown';
          hintError.textContent = `Clue unavailable: ${error.message}`;
          hintError.hidden = false;
        }
      });

      hintHead.append(hintTitleGroup, hintBtn);
      hintSection.append(hintHead);
      if (savedHintTexts.length || !completed) hintSection.append(hintList, hintError);
    }

    // Attempt Feedback / Retry Guidance Box
    const feedback = document.createElement('div');
    feedback.className = 'attempt-feedback-box';
    feedback.setAttribute('role', 'status');
    feedback.setAttribute('aria-live', 'polite');

    if (completed) {
      feedback.classList.add(completed.correct ? 'is-correct' : 'is-incorrect');
      const heading = document.createElement('strong');
      if (completed.correct && completed.attempt_number === 2) {
        heading.textContent = completed.independent_attempt
          ? 'Nice recovery! You solved it on your independent retry.'
          : 'Correct on your second attempt!';
      } else if (completed.correct) {
        heading.textContent = 'Correct on your first try!';
      } else {
        heading.textContent = 'Let’s review the solution';
      }
      const details = document.createElement('p');
      details.textContent = `${completed.explanation || ''} Correct answer: ${completed.correct_answer}`;
      feedback.append(heading, details);
    } else if (attemptState?.retry_available) {
      feedback.classList.add('is-retry');
      const heading = document.createElement('strong');
      heading.textContent = 'Not quite yet — you have an independent retry!';
      const details = document.createElement('p');
      details.textContent = 'Take another look and try adjusting your answer before the solution is shown. Solving it without extra clues builds your mistake-recovery score.';
      feedback.append(heading, details);
    } else {
      feedback.hidden = true;
    }

    // Action Footer
    const footer = document.createElement('div');
    footer.className = 'question-footer-actions';

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'secondary-button';
    prevBtn.textContent = '← Previous';
    prevBtn.disabled = state.index === 0;
    prevBtn.addEventListener('click', () => {
      state.index -= 1;
      void sendLearnerEvent({
        eventType: 'question_revisited',
        conceptId: state.assessment.concept_id,
        questionId: questions[state.index].question_id,
        attemptNumber: (state.attempts.get(questions[state.index].question_id)?.attempt_number || 0) + 1,
      });
      renderSession();
    });

    const primaryBtn = document.createElement('button');
    primaryBtn.type = 'button';
    primaryBtn.className = 'primary-button';

    const allDone = state.completedQuestions.size === questions.length;
    if (completed) {
      primaryBtn.textContent = allDone && state.index === questions.length - 1
        ? 'View results →'
        : state.index < questions.length - 1
          ? 'Next question →'
          : 'Go to next unanswered →';
    } else {
      primaryBtn.textContent = attemptState?.retry_available ? 'Submit retry' : 'Check answer';
    }

    primaryBtn.addEventListener('click', async () => {
      if (completed) {
        if (state.index < questions.length - 1) {
          state.index += 1;
          renderSession();
          return;
        }
        const firstIncomplete = questions.findIndex((q) => !state.completedQuestions.has(q.question_id));
        if (firstIncomplete !== -1) {
          state.index = firstIncomplete;
          renderSession();
          return;
        }
        const summary = state.completionSummary || [...state.completedQuestions.values()].find((r) => r.assessment_completed) || [...state.completedQuestions.values()].at(-1);
        state.result = {
          assessment_id: state.assessment.assessment_id,
          student_id: state.assessment.student_id,
          concept_id: state.assessment.concept_id,
          correct_count: summary.correct_count,
          question_count: summary.question_count,
          score_percentage: summary.score_percentage,
          recommended_next_activity: summary.correct_count < summary.question_count
            ? 'Review the questions you missed and try explaining the core idea in your own words.'
            : 'Great work! Explain the concept in your own words or try a longer or challenge set.',
          questions: questions.map((item) => {
            const comp = state.completedQuestions.get(item.question_id);
            return {
              question_id: item.question_id,
              question: item.question,
              answer_kind: item.answer_kind,
              submitted_answer: state.answers.get(item.question_id) || '',
              ...comp,
              source_references: item.source_references,
              used_hint: (state.hints.get(item.question_id) || 0) > 0,
              confidence: state.confidences.get(item.question_id) ?? null,
            };
          }),
          explainBackResult: null,
        };
        showPracticePane('results');
        renderResults();
        await onRefreshProgress?.();
        return;
      }

      const answerVal = answerControl.getValue();
      if (!answerVal.trim()) {
        feedback.hidden = false;
        feedback.className = 'attempt-feedback-box is-warning';
        feedback.innerHTML = '<strong>Enter an answer first</strong><p>Provide or choose an answer before checking it.</p>';
        answerControl.focus();
        return;
      }
      if (question.answer_kind === 'numeric' || question.answer_kind === 'calculation') {
        const check = validateNumericInput(answerVal, question.answer_kind);
        if (!check.valid) {
          feedback.hidden = false;
          feedback.className = 'attempt-feedback-box is-warning';
          feedback.innerHTML = `<strong>Check your number format</strong><p>${check.reason}</p>`;
          answerControl.focus();
          return;
        }
      }

      const chosenConfidence = state.confidences.get(question.question_id);
      if (chosenConfidence === undefined || chosenConfidence === null) {
        feedback.hidden = false;
        feedback.className = 'attempt-feedback-box is-warning';
        feedback.innerHTML = '<strong>Select your confidence</strong><p>Choose a confidence level on the scale above before checking your answer.</p>';
        return;
      }

      primaryBtn.disabled = true;
      primaryBtn.textContent = 'Checking…';
      try {
        await state.started.get(question.question_id);
        const response = await teachingClient.submitPracticeAttempt({
          assessmentId: state.assessment.assessment_id,
          questionId: question.question_id,
          answer: answerVal,
          confidence: Number(chosenConfidence),
        });
        state.answers.set(question.question_id, answerVal);
        state.attempts.set(question.question_id, response);
        if (response.retry_available) {
          // Require fresh confidence confirmation on independent retry.
          state.confidences.delete(question.question_id);
        }
        if (response.answer_revealed) {
          state.completedQuestions.set(question.question_id, response);
        }
        if (response.assessment_completed) {
          state.completionSummary = response;
        }
        renderSession();
      } catch (error) {
        primaryBtn.disabled = false;
        primaryBtn.textContent = attemptState?.retry_available ? 'Submit retry' : 'Check answer';
        feedback.hidden = false;
        feedback.className = 'attempt-feedback-box is-incorrect';
        const h = document.createElement('strong');
        h.textContent = 'Could not check answer';
        const p = document.createElement('p');
        p.textContent = error.message;
        feedback.replaceChildren(h, p);
      }
    });

    footer.append(prevBtn, primaryBtn);
    card.append(metaRow, promptHeading, answerControl.element, confidenceBlock, hintSection, feedback, footer);
    container.append(card);
  }

  function renderResults() {
    const state = practiceTestState;
    if (!state?.result) return;
    const container = $('practice-results-stage');
    container.replaceChildren();
    const result = state.result;
    const pct = Math.round(result.score_percentage);

    // Top Hero Results Card
    const hero = document.createElement('section');
    hero.className = 'panel results-hero-card';

    const ringWrap = document.createElement('div');
    ringWrap.className = 'results-score-ring-wrap';
    const radius = 44;
    const circumference = 2 * Math.PI * radius;
    const offset = circumference - (pct / 100) * circumference;
    ringWrap.innerHTML = `
      <svg class="score-ring-svg" viewBox="0 0 110 110" aria-hidden="true">
        <circle class="score-ring-track" cx="55" cy="55" r="${radius}" />
        <circle class="score-ring-fill" cx="55" cy="55" r="${radius}" stroke-dasharray="${circumference.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" />
      </svg>
      <div class="score-ring-label"><strong>${pct}%</strong><span>${result.correct_count}/${result.question_count}</span></div>
    `;

    const summaryCol = document.createElement('div');
    summaryCol.className = 'results-summary-col';
    const kicker = document.createElement('span');
    kicker.className = 'panel-kicker';
    kicker.textContent = `${STAGE_LABELS[state.assessment.questions[0]?.question_type] || 'PRACTICE'} COMPLETE`;
    const heading = document.createElement('h2');
    heading.textContent = `${result.correct_count} of ${result.question_count} correct`;
    const advice = document.createElement('p');
    advice.textContent = result.recommended_next_activity;

    const hintsUsedTotal = result.questions.filter((q) => q.used_hint).length;
    const retryRecoveries = result.questions.filter((q) => q.correct && q.attempt_number === 2).length;
    const confidences = result.questions.map((q) => q.confidence).filter((c) => typeof c === 'number');
    const avgConf = confidences.length ? Math.round(confidences.reduce((a, b) => a + b, 0) / confidences.length) : null;

    const pills = document.createElement('div');
    pills.className = 'results-stat-pills';
    pills.innerHTML = `
      <span class="stat-pill">Clues used on ${hintsUsedTotal} question${hintsUsedTotal === 1 ? '' : 's'}</span>
      <span class="stat-pill">Recovered on retry: ${retryRecoveries}</span>
      <span class="stat-pill">Avg. confidence: ${avgConf === null ? 'Not measured' : `${avgConf}%`}</span>
    `;

    const actions = document.createElement('div');
    actions.className = 'results-actions-row';

    const againBtn = document.createElement('button');
    againBtn.type = 'button';
    againBtn.className = 'primary-button';
    againBtn.textContent = 'Practise another set';
    againBtn.addEventListener('click', () => {
      practiceTestState = null;
      showPracticePane('setup');
      void refreshEligibility();
    });

    const reviewMistakesBtn = document.createElement('button');
    reviewMistakesBtn.type = 'button';
    reviewMistakesBtn.className = 'secondary-button';
    reviewMistakesBtn.textContent = 'Review mistakes';
    reviewMistakesBtn.hidden = result.correct_count === result.question_count;
    reviewMistakesBtn.addEventListener('click', () => {
      state.resultFilter = 'incorrect';
      renderResults();
      document.querySelector('#results-breakdown-section')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    const backLearnBtn = document.createElement('button');
    backLearnBtn.type = 'button';
    backLearnBtn.className = 'secondary-button';
    backLearnBtn.textContent = 'Return to classroom';
    backLearnBtn.addEventListener('click', () => onNavigateView?.('learn'));

    const viewProgressBtn = document.createElement('button');
    viewProgressBtn.type = 'button';
    viewProgressBtn.className = 'secondary-button';
    viewProgressBtn.textContent = 'My Progress →';
    viewProgressBtn.addEventListener('click', () => onNavigateView?.('progress'));

    actions.append(againBtn, reviewMistakesBtn, backLearnBtn, viewProgressBtn);
    summaryCol.append(kicker, heading, advice, pills, actions);
    hero.append(ringWrap, summaryCol);
    container.append(hero);

    // Explain-Back Card (available whenever at least one document is indexed)
    const docs = getDocuments?.() || [];
    const resolvedDocId = resolveExplainBackDocumentId({
      selectedDocumentId: state.documentId,
      questions: result.questions,
      documents: docs,
    });

    const explainCard = document.createElement('section');
    explainCard.className = 'panel explain-back-card';
    explainCard.id = 'explain-back-card';
    const ebHeader = document.createElement('div');
    ebHeader.className = 'panel-heading';
    ebHeader.innerHTML = '<div><span class="panel-kicker">OWN-WORDS CHECK</span><h3>Can you explain why this method works?</h3></div>';

    const ebPrompt = document.createElement('p');
    ebPrompt.className = 'explain-back-prompt';
    ebPrompt.textContent = `Explain in your own words how or why the core idea for “${state.topic}” works. Focus on reasoning rather than copying a sentence.`;

    if (!resolvedDocId) {
      const noDoc = document.createElement('p');
      noDoc.className = 'source-status';
      noDoc.textContent = 'Index a PDF in Study Materials to evaluate your own-words explanation against course notes.';
      explainCard.append(ebHeader, ebPrompt, noDoc);
    } else {
      let chosenDocId = resolvedDocId;
      if (!state.documentId && docs.length > 1) {
        const docPickerLabel = document.createElement('label');
        docPickerLabel.className = 'field-label';
        docPickerLabel.textContent = 'Reference document for evaluation';
        const docPicker = document.createElement('select');
        docPicker.className = 'source-select';
        docs.forEach((doc) => docPicker.add(new Option(doc.filename, doc.document_id)));
        docPicker.value = chosenDocId;
        docPicker.addEventListener('change', () => { chosenDocId = docPicker.value; });
        explainCard.append(ebHeader, ebPrompt, docPickerLabel, docPicker);
      } else {
        explainCard.append(ebHeader, ebPrompt);
      }

      const ebTextarea = document.createElement('textarea');
      ebTextarea.id = 'explain-back-input';
      ebTextarea.rows = 3;
      ebTextarea.maxLength = 2000;
      ebTextarea.minLength = 10;
      ebTextarea.placeholder = 'Write at least a sentence explaining the method and why each step works…';

      const ebCounter = document.createElement('div');
      ebCounter.className = 'char-counter-row';
      ebCounter.innerHTML = '<span>Evaluated locally against course notes; raw text is never stored.</span><span>0 / 2000</span>';
      ebTextarea.addEventListener('input', () => {
        ebCounter.lastElementChild.textContent = `${ebTextarea.value.length} / 2000`;
      });

      const ebFooter = document.createElement('div');
      ebFooter.className = 'explain-back-footer';
      const ebBtn = document.createElement('button');
      ebBtn.type = 'button';
      ebBtn.className = 'primary-button';
      ebBtn.id = 'submit-explain-back';

      const ebResultBox = document.createElement('div');
      ebResultBox.className = 'explain-back-result';
      ebResultBox.setAttribute('role', 'status');
      ebResultBox.setAttribute('aria-live', 'polite');

      if (result.explainBackResult) {
        ebTextarea.hidden = true;
        ebCounter.hidden = true;
        ebBtn.textContent = 'Explanation evaluated';
        ebBtn.disabled = true;
        const scorePct = Math.round(result.explainBackResult.evaluation_score * 100);
        ebResultBox.classList.add('is-evaluated');
        ebResultBox.innerHTML = `<strong>Understanding score: ${scorePct}%</strong><p></p>`;
        ebResultBox.querySelector('p').textContent = result.explainBackResult.feedback;
      } else {
        ebBtn.textContent = 'Check my explanation';
        ebResultBox.hidden = true;
      }

      ebBtn.addEventListener('click', async () => {
        ebBtn.disabled = true;
        ebBtn.textContent = 'Evaluating…';
        ebResultBox.hidden = false;
        ebResultBox.className = 'explain-back-result';
        ebResultBox.textContent = 'Checking your explanation against the study material…';
        try {
          result.explainBackResult = await teachingClient.submitExplainBack({
            conceptId: state.assessment.concept_id,
            question: `Explain why the key method for ${state.topic} works.`,
            documentId: chosenDocId,
            responseText: ebTextarea.value,
          });
          renderResults();
          await onRefreshProgress?.();
        } catch (error) {
          ebBtn.disabled = false;
          ebBtn.textContent = 'Check my explanation';
          ebResultBox.className = 'explain-back-result is-error';
          ebResultBox.textContent = `Explanation was not evaluated: ${error.message}`;
        }
      });

      ebFooter.append(ebBtn);
      explainCard.append(ebTextarea, ebCounter, ebFooter, ebResultBox);
    }
    container.append(explainCard);

    // Question Breakdown
    const breakdown = document.createElement('section');
    breakdown.className = 'panel results-breakdown-card';
    breakdown.id = 'results-breakdown-section';

    const bdHeader = document.createElement('div');
    bdHeader.className = 'panel-heading';
    bdHeader.innerHTML = '<div><span class="panel-kicker">QUESTION REVIEW</span><h3>Detailed breakdown</h3></div>';

    const filterGroup = document.createElement('div');
    filterGroup.className = 'filter-pills-row';
    for (const [key, label] of [['all', 'All'], ['incorrect', 'Needs review'], ['correct', 'Correct']]) {
      const fBtn = document.createElement('button');
      fBtn.type = 'button';
      fBtn.className = `filter-pill${state.resultFilter === key ? ' active' : ''}`;
      fBtn.textContent = label;
      fBtn.addEventListener('click', () => {
        state.resultFilter = key;
        renderResults();
      });
      filterGroup.append(fBtn);
    }
    bdHeader.append(filterGroup);

    const list = document.createElement('ol');
    list.className = 'practice-results-list';
    const filtered = result.questions.filter((item) => {
      if (state.resultFilter === 'correct') return item.correct;
      if (state.resultFilter === 'incorrect') return !item.correct;
      return true;
    });

    if (!filtered.length) {
      const emptyNote = document.createElement('p');
      emptyNote.className = 'source-status';
      emptyNote.textContent = 'No questions match this filter.';
      breakdown.append(bdHeader, emptyNote);
    } else {
      filtered.forEach((item) => {
        const entry = document.createElement('li');
        entry.className = `result-item-card ${item.correct ? 'is-correct' : 'is-incorrect'}`;

        const top = document.createElement('div');
        top.className = 'result-item-top';
        const statusBadge = document.createElement('span');
        statusBadge.className = `result-status-badge ${item.correct ? 'is-correct' : 'is-incorrect'}`;
        statusBadge.textContent = item.correct
          ? (item.attempt_number === 2 ? 'Recovered on retry' : 'Correct')
          : 'Needs review';
        const metaRight = document.createElement('span');
        metaRight.className = 'result-item-meta';
        metaRight.textContent = `${item.used_hint ? 'Clue used' : 'No clues'}${item.confidence !== null ? ` · Confidence ${item.confidence}%` : ''}`;
        top.append(statusBadge, metaRight);

        const qTitle = document.createElement('strong');
        qTitle.textContent = item.question;

        const answersGrid = document.createElement('div');
        answersGrid.className = 'result-answers-compare';
        const yourAns = document.createElement('div');
        yourAns.innerHTML = '<span>Your answer</span><strong></strong>';
        yourAns.querySelector('strong').textContent = item.submitted_answer || '—';
        const corrAns = document.createElement('div');
        corrAns.innerHTML = '<span>Expected answer</span><strong></strong>';
        corrAns.querySelector('strong').textContent = item.correct_answer;
        answersGrid.append(yourAns, corrAns);

        const exp = document.createElement('p');
        exp.className = 'result-explanation';
        exp.textContent = item.explanation;

        const src = document.createElement('small');
        src.className = 'result-source';
        src.textContent = item.source_references?.length
          ? `Source: ${item.source_references.join('; ')}`
          : 'Source-grounded in the selected study library.';

        entry.append(top, qTitle, answersGrid, exp, src);
        list.append(entry);
      });
      breakdown.append(bdHeader, list);
    }

    if (state.assessment.evaluation_note) {
      const note = document.createElement('p');
      note.className = 'assessment-evaluation-note';
      note.textContent = state.assessment.evaluation_note;
      breakdown.append(note);
    }
    container.append(breakdown);
  }

  bindSetupEvents();
  syncQuestionCountUi();

  return {
    setStage,
    refreshEligibility,
    openFromLesson(topic, documentId) {
      if (topic && $('practice-topic')) $('practice-topic').value = topic;
      if (documentId && $('practice-source-select')) $('practice-source-select').value = documentId;
      if (!practiceTestState) showPracticePane('setup');
      void refreshEligibility();
    },
    updateQuickTopics(topics = []) {
      const strip = $('practice-quick-topics');
      if (!strip) return;
      strip.replaceChildren();
      topics.slice(0, 5).forEach((topic) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'topic-chip';
        btn.textContent = topic;
        btn.addEventListener('click', () => {
          $('practice-topic').value = topic;
          scheduleEligibilityCheck();
        });
        strip.append(btn);
      });
    },
  };
}
