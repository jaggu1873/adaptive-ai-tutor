export const ROLE3_SUPPORTED_CONCEPTS = new Set([
  'activation_function',
  'artificial_neuron',
  'backpropagation',
]);

const INTERVENTION_LABELS = {
  FOUNDATIONAL_SUPPORT: 'Foundational Support',
  GUIDED_PRACTICE: 'Guided Practice',
  ADVANCED_PRACTICE: 'Advanced Practice',
};

const ACTIVITY_LABELS = {
  lesson_opened: 'Lesson opened',
  lesson_step_viewed: 'Lesson step viewed',
  lesson_step_completed: 'Lesson step finished',
  lesson_completed: 'Lesson completed',
  audio_started: 'Audio started',
  audio_paused: 'Audio paused',
  audio_resumed: 'Audio resumed',
  audio_replayed: 'Step replayed',
  lesson_navigated_away: 'Left lesson view',
  practice_test_started: 'Practice started',
  question_started: 'Question started',
  question_viewed: 'Question viewed',
  question_revisited: 'Question revisited',
  hint_requested: 'Clue requested',
  answer_changed: 'Answer revised',
  answer_submitted: 'Answer checked',
  test_submitted: 'Session completed',
  test_abandoned: 'Session exited early',
  explanation_submitted: 'Explanation evaluated',
};

export function formatConceptName(conceptId) {
  return String(conceptId || '')
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function formatMisconceptionName(category) {
  return String(category || '')
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function buildStudentSignalCards(evidence) {
  const f = evidence?.features || {};
  const counts = evidence?.observation_counts || {};
  const targets = evidence?.target_only_evidence || {};
  const tCounts = evidence?.target_only_counts || {};

  const pct = (val) => (typeof val === 'number' && Number.isFinite(val) ? `${Math.round(val * 100)}%` : 'Not yet measured');
  const retryAvailable = Number(f.retry_observation_available) === 1 && typeof f.independent_retry_success === 'number';
  const calibrationText = typeof f.confidence_calibration_error === 'number'
    ? `${Math.max(0, Math.round((1 - f.confidence_calibration_error) * 100))}% match (±${Math.round(f.confidence_calibration_error * 100)}% gap)`
    : 'Not yet measured';

  return [
    {
      title: 'How accurately you judge your answers',
      value: calibrationText,
      ratio: typeof f.confidence_calibration_error === 'number' ? Math.max(0, 1 - f.confidence_calibration_error) : null,
      detail: typeof f.avg_confidence === 'number'
        ? `Average confidence: ${Math.round(f.avg_confidence * 100)}% across ${counts.avg_confidence || 0} rated answer(s).`
        : 'Rate your confidence during practice to measure self-judgment.',
      measured: typeof f.confidence_calibration_error === 'number',
    },
    {
      title: 'How often you solve without help',
      value: pct(f.independent_attempt_rate),
      ratio: typeof f.independent_attempt_rate === 'number' ? f.independent_attempt_rate : null,
      detail: counts.independent_attempt_rate
        ? `Measured across ${counts.independent_attempt_rate} practice first attempt(s).`
        : 'Complete guided practice questions to observe independent solving.',
      measured: typeof f.independent_attempt_rate === 'number',
    },
    {
      title: 'How often you use clues',
      value: pct(f.hint_usage_rate),
      ratio: typeof f.hint_usage_rate === 'number' ? f.hint_usage_rate : null,
      detail: counts.hint_usage_rate
        ? `Tracks how frequently clues were requested across ${counts.hint_usage_rate} practice question(s).`
        : 'Not yet measured in guided practice.',
      measured: typeof f.hint_usage_rate === 'number',
    },
    {
      title: 'How well you recover after mistakes',
      value: retryAvailable ? pct(f.independent_retry_success) : 'Not yet measured',
      ratio: retryAvailable ? f.independent_retry_success : null,
      detail: retryAvailable
        ? `Based on ${counts.independent_retry_success || 0} independent retry attempt(s).`
        : 'Appears after you retry a missed practice question without extra clues.',
      measured: retryAvailable,
    },
    {
      title: 'How clearly you explain why it works',
      value: pct(f.explain_back_score),
      ratio: typeof f.explain_back_score === 'number' ? f.explain_back_score : null,
      detail: counts.explain_back_score
        ? `Based on ${counts.explain_back_score} own-words explanation check(s).`
        : 'Submit an own-words explanation after a practice session.',
      measured: typeof f.explain_back_score === 'number',
    },
    {
      title: 'Long-term & challenge checks',
      value: typeof targets.transfer_score === 'number' || typeof targets.delayed_recall_score === 'number'
        ? `${typeof targets.transfer_score === 'number' ? `Challenge ${Math.round(targets.transfer_score * 100)}%` : 'Challenge —'}${typeof targets.delayed_recall_score === 'number' ? ` · Memory ${Math.round(targets.delayed_recall_score * 100)}%` : ''}`
        : 'Not yet measured',
      ratio: typeof targets.transfer_score === 'number' ? targets.transfer_score : (typeof targets.delayed_recall_score === 'number' ? targets.delayed_recall_score : null),
      detail: `Challenge attempts: ${tCounts.transfer_score || 0} · 24h memory checks: ${tCounts.delayed_recall_score || 0}.`,
      measured: typeof targets.transfer_score === 'number' || typeof targets.delayed_recall_score === 'number',
    },
  ];
}

export function summarizeStudentEvents(events = []) {
  const verifiedEvents = events.filter((e) => e.is_verified === true);
  const answers = verifiedEvents.filter((e) => e.event_type === 'answer_submitted');
  const firstPractice = new Map();
  for (const ev of answers) {
    if (ev.question_type === 'practice' && ev.question_id && !firstPractice.has(ev.question_id)) {
      firstPractice.set(ev.question_id, ev);
    }
  }
  const lessonsOpened = new Set(events.filter((e) => e.event_type === 'lesson_opened').map((e) => e.concept_id));
  const lessonsCompleted = new Set(events.filter((e) => e.event_type === 'lesson_completed').map((e) => e.concept_id));
  const verifiedCorrect = answers.filter((e) => e.is_correct === true).length;
  const accuracy = answers.length ? Math.round((verifiedCorrect * 100) / answers.length) : null;
  const practiceFirstList = [...firstPractice.values()];
  const independentCount = practiceFirstList.filter((e) => e.independent_attempt === true).length;
  const independentRate = practiceFirstList.length
    ? Math.round((independentCount * 100) / practiceFirstList.length)
    : null;

  const byConcept = new Map();
  for (const ev of answers) {
    const entry = byConcept.get(ev.concept_id) || {
      conceptId: ev.concept_id,
      attempts: 0,
      correct: 0,
      hints: 0,
      misconceptions: new Set(),
      confidences: [],
    };
    entry.attempts += 1;
    if (ev.is_correct === true) entry.correct += 1;
    if (ev.used_hint === true) entry.hints += 1;
    if (ev.misconception_category) entry.misconceptions.add(ev.misconception_category);
    if (typeof ev.confidence === 'number') entry.confidences.push(ev.confidence);
    byConcept.set(ev.concept_id, entry);
  }

  const allConcepts = new Set([
    ...events.map((e) => e.concept_id).filter(Boolean),
    ...byConcept.keys(),
  ]);

  const latestVerified = [...verifiedEvents]
    .filter((e) => ['answer_submitted', 'explanation_submitted'].includes(e.event_type))
    .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))[0];

  return {
    verifiedEvents,
    answers,
    lessonsOpenedCount: lessonsOpened.size,
    lessonsCompletedCount: lessonsCompleted.size,
    questionsAttempted: answers.length,
    observedAccuracy: accuracy,
    independentSolveRate: independentRate,
    byConcept,
    studiedConcepts: [...allConcepts],
    latestEvidenceConceptId: latestVerified?.concept_id || null,
  };
}

export function createProgressController({
  teachingClient,
  sendLearnerEvent,
  onNavigateView,
}) {
  const $ = (id) => document.getElementById(id);
  let selectedConceptId = null;
  let lastEvents = [];

  async function renderConceptEvidence(conceptId) {
    selectedConceptId = conceptId;
    const output = $('mastery-demo-output');
    const signalsGrid = $('progress-signals-grid');

    document.querySelectorAll('#progress-concept-pills .concept-pill').forEach((pill) => {
      pill.classList.toggle('active', pill.dataset.concept === conceptId);
    });

    if (!conceptId) {
      output.dataset.state = 'empty';
      output.innerHTML = `
        <div class="empty-state-box">
          <strong>No verified topic evidence yet</strong>
          <p>Complete a practice session or check your starting level to see your real observed strengths and personalized guidance here.</p>
          <div class="empty-state-actions">
            <button type="button" class="primary-button" data-jump="learn">Open Classroom</button>
            <button type="button" class="secondary-button" data-jump="practice">Start Practice</button>
          </div>
        </div>
      `;
      output.querySelectorAll('[data-jump]').forEach((btn) => {
        btn.addEventListener('click', () => onNavigateView?.(btn.dataset.jump));
      });
      if (signalsGrid) signalsGrid.replaceChildren();
      return;
    }

    output.dataset.state = 'loading';
    output.textContent = `Loading verified evidence for ${formatConceptName(conceptId)}…`;

    try {
      const evidence = await teachingClient.getLearnerEvidence({ conceptId });
      renderSignalsCards(signalsGrid, evidence);

      const obsAccuracy = typeof evidence.features.practice_accuracy === 'number'
        ? `${Math.round(evidence.features.practice_accuracy * 100)}%`
        : 'Not yet measured';
      const diagAccuracy = typeof evidence.features.diagnostic_accuracy === 'number'
        ? `${Math.round(evidence.features.diagnostic_accuracy * 100)}%`
        : 'Not yet measured';
      const explainVal = typeof evidence.features.explain_back_score === 'number'
        ? `${Math.round(evidence.features.explain_back_score * 100)}%`
        : 'Not yet measured';
      const misconceptionVal = typeof evidence.features.misconception_rate === 'number'
        ? `${Math.round(evidence.features.misconception_rate * 100)}%`
        : 'Not yet measured';

      const wrapper = document.createElement('div');
      wrapper.className = 'evidence-comparison-grid';

      const observedCol = document.createElement('div');
      observedCol.className = 'evidence-subcard';
      observedCol.innerHTML = `
        <div class="evidence-subcard-head">
          <span class="card-micro-label">DIRECT OBSERVATIONS</span>
          <strong>${formatConceptName(conceptId)}</strong>
        </div>
        <dl class="evidence-dl">
          <div><dt>Practice accuracy (first tries)</dt><dd>${obsAccuracy}</dd></div>
          <div><dt>Starting baseline check</dt><dd>${diagAccuracy}</dd></div>
          <div><dt>Own-words explanation</dt><dd>${explainVal}</dd></div>
          <div><dt>Mistake patterns noticed</dt><dd>${misconceptionVal}</dd></div>
        </dl>
      `;

      const modelCol = document.createElement('div');
      modelCol.className = 'evidence-subcard is-model-card';

      if (!evidence.recommendation_supported) {
        modelCol.innerHTML = `
          <div class="evidence-subcard-head">
            <span class="card-micro-label">ADAPTIVE MODEL ESTIMATE</span>
            <strong>Not enabled for this topic</strong>
          </div>
          <p class="model-limitation-note">The trained mastery prediction model currently supports Neural Network topics (Activation Function, Artificial Neuron, Backpropagation). For “${formatConceptName(conceptId)}”, your real observed practice and clue data is shown directly without estimating a synthetic score.</p>
        `;
      } else if (!evidence.recommendation) {
        modelCol.innerHTML = `
          <div class="evidence-subcard-head">
            <span class="card-micro-label">ADAPTIVE MODEL ESTIMATE</span>
            <strong>Waiting for practice observations</strong>
          </div>
          <p class="model-limitation-note">${evidence.recommendation_unavailable_reason || 'Complete at least one check on this topic to compute a personalized next step.'}</p>
        `;
      } else {
        const rec = evidence.recommendation;
        const masteryPct = Math.round(rec.mastery_percentage);
        const categoryName = INTERVENTION_LABELS[rec.intervention_category] || rec.intervention_category;
        modelCol.innerHTML = `
          <div class="evidence-subcard-head">
            <span class="card-micro-label">MODEL-ESTIMATED MASTERY (ANN)</span>
            <span class="intervention-badge">${categoryName}</span>
          </div>
          <div class="mastery-meter-row">
            <strong class="mastery-big-number">${masteryPct}%</strong>
            <div class="mastery-bar-track"><div class="mastery-bar-fill" style="width:${masteryPct}%"></div></div>
          </div>
          <p class="mastery-distinction-note">Estimated from your observed signals and distinguished from raw practice accuracy (${obsAccuracy}).</p>
          <dl class="evidence-dl">
            <div><dt>Recommended next step</dt><dd></dd></div>
            <div><dt>Why this helps</dt><dd></dd></div>
            <div><dt>Suggested activity</dt><dd></dd></div>
          </dl>
        `;
        const dds = modelCol.querySelectorAll('dd');
        dds[0].textContent = rec.recommended_action;
        dds[1].textContent = rec.recommendation_reason;
        dds[2].textContent = rec.suggested_activity;
      }

      wrapper.append(observedCol, modelCol);
      output.replaceChildren(wrapper);
      output.dataset.state = 'success';
    } catch (error) {
      output.dataset.state = 'error';
      output.textContent = `Could not load topic insights: ${error.message}`;
    }
  }

  function renderSignalsCards(container, evidence) {
    if (!container) return;
    container.replaceChildren();
    const cards = buildStudentSignalCards(evidence);
    cards.forEach((item) => {
      const card = document.createElement('article');
      card.className = `panel signal-card${item.measured ? '' : ' is-unmeasured'}`;
      const title = document.createElement('span');
      title.className = 'signal-card-title';
      title.textContent = item.title;

      const value = document.createElement('strong');
      value.className = 'signal-card-value';
      value.textContent = item.value;

      const bar = document.createElement('div');
      bar.className = 'signal-bar-track';
      if (item.ratio !== null) {
        const fill = document.createElement('div');
        fill.className = 'signal-bar-fill';
        fill.style.width = `${Math.max(4, Math.min(100, Math.round(item.ratio * 100)))}%`;
        bar.append(fill);
      }

      const detail = document.createElement('p');
      detail.className = 'signal-card-detail';
      detail.textContent = item.detail;

      card.append(title, value, bar, detail);
      container.append(card);
    });
  }

  function renderConceptPills(summary) {
    const container = $('progress-concept-pills');
    if (!container) return;
    container.replaceChildren();

    const concepts = [...new Set([...summary.studiedConcepts, ...ROLE3_SUPPORTED_CONCEPTS])];
    if (!concepts.length) return;

    concepts.forEach((conceptId) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'concept-pill';
      btn.dataset.concept = conceptId;
      const studied = summary.studiedConcepts.includes(conceptId);
      const supported = ROLE3_SUPPORTED_CONCEPTS.has(conceptId);
      btn.textContent = `${formatConceptName(conceptId)}${supported ? ' · Model' : studied ? '' : ' · New'}`;
      btn.addEventListener('click', () => {
        void renderConceptEvidence(conceptId);
      });
      container.append(btn);
    });
  }

  function renderKpis(summary) {
    const grid = $('progress-kpi-grid');
    if (!grid) return;
    grid.replaceChildren();

    const kpis = [
      {
        label: 'Lessons completed',
        value: summary.lessonsCompletedCount > 0 ? String(summary.lessonsCompletedCount) : String(summary.lessonsOpenedCount),
        sub: summary.lessonsOpenedCount > 0
          ? `${summary.lessonsOpenedCount} topic${summary.lessonsOpenedCount === 1 ? '' : 's'} opened`
          : 'No lessons opened yet',
      },
      {
        label: 'Questions answered',
        value: String(summary.questionsAttempted),
        sub: summary.questionsAttempted > 0 ? 'Server-verified attempts' : 'Start practice to record',
      },
      {
        label: 'Observed accuracy',
        value: summary.observedAccuracy === null ? 'Not yet measured' : `${summary.observedAccuracy}%`,
        sub: summary.answers.length
          ? `${summary.answers.filter((a) => a.is_correct === true).length} of ${summary.answers.length} checked answers`
          : 'No checked answers yet',
      },
      {
        label: 'Independent solves',
        value: summary.independentSolveRate === null ? 'Not yet measured' : `${summary.independentSolveRate}%`,
        sub: 'First-try answers without clues',
      },
    ];

    kpis.forEach((kpi) => {
      const card = document.createElement('article');
      card.className = 'panel kpi-card';
      const label = document.createElement('span');
      label.className = 'kpi-label';
      label.textContent = kpi.label;
      const val = document.createElement('strong');
      val.className = 'kpi-value';
      val.textContent = kpi.value;
      const sub = document.createElement('small');
      sub.className = 'kpi-sub';
      sub.textContent = kpi.sub;
      card.append(label, val, sub);
      grid.append(card);
    });
  }

  function renderConceptsBreakdown(summary) {
    const container = $('progress-concepts-breakdown');
    if (!container) return;
    container.replaceChildren();

    if (!summary.byConcept.size) {
      container.innerHTML = '<p class="source-status">Complete a practice session to see your strong topics and concepts that need extra review.</p>';
      return;
    }

    const strong = [];
    const attention = [];
    for (const item of summary.byConcept.values()) {
      const acc = Math.round((item.correct * 100) / item.attempts);
      const entry = { ...item, accuracy: acc };
      if (acc >= 75 && item.misconceptions.size === 0) strong.push(entry);
      else attention.push(entry);
    }

    const addGroup = (headingText, items, kind) => {
      const group = document.createElement('div');
      group.className = `concept-group ${kind}`;
      const h = document.createElement('h4');
      h.textContent = headingText;
      group.append(h);

      if (!items.length) {
        const empty = document.createElement('p');
        empty.className = 'source-status';
        empty.textContent = kind === 'is-strong' ? 'Keep practicing to build strong concepts.' : 'No areas flagged for extra review yet.';
        group.append(empty);
      } else {
        items.forEach((item) => {
          const row = document.createElement('div');
          row.className = 'concept-bar-row';
          const top = document.createElement('div');
          top.className = 'concept-bar-top';
          const nameBtn = document.createElement('button');
          nameBtn.type = 'button';
          nameBtn.className = 'text-button';
          nameBtn.textContent = formatConceptName(item.conceptId);
          nameBtn.addEventListener('click', () => { void renderConceptEvidence(item.conceptId); });
          const stat = document.createElement('span');
          stat.textContent = `${item.accuracy}% (${item.correct}/${item.attempts})${item.hints ? ` · ${item.hints} clue${item.hints === 1 ? '' : 's'}` : ''}`;
          top.append(nameBtn, stat);

          const track = document.createElement('div');
          track.className = 'signal-bar-track';
          const fill = document.createElement('div');
          fill.className = `signal-bar-fill ${kind}`;
          fill.style.width = `${Math.max(6, item.accuracy)}%`;
          track.append(fill);

          row.append(top, track);
          if (item.misconceptions.size) {
            const misc = document.createElement('small');
            misc.className = 'misconception-note';
            misc.textContent = `Watch out for: ${[...item.misconceptions].map(formatMisconceptionName).join(', ')}`;
            row.append(misc);
          }
          group.append(row);
        });
      }
      container.append(group);
    };

    addGroup('Concepts needing attention', attention, 'is-attention');
    addGroup('Strong concepts', strong, 'is-strong');
  }

  function renderTimeline(events) {
    const list = $('event-progress-list');
    if (!list) return;
    list.replaceChildren();

    if (!events.length) {
      const li = document.createElement('li');
      li.className = 'empty-list-item';
      li.textContent = 'No learning activity recorded yet. Start a lesson or practice session.';
      list.append(li);
      return;
    }

    const recent = [...events]
      .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))
      .slice(0, 18);

    for (const ev of recent) {
      const li = document.createElement('li');
      li.className = 'recent-activity-item';
      const dot = document.createElement('span');
      dot.className = `timeline-dot${ev.is_verified ? ' is-verified' : ''}`;
      const body = document.createElement('div');
      body.className = 'timeline-body';
      const title = document.createElement('strong');
      const outcome = ev.event_type === 'answer_submitted' && typeof ev.is_correct === 'boolean'
        ? ` · ${ev.is_correct ? 'Correct' : 'Needs review'}`
        : ev.event_type === 'explanation_submitted' && typeof ev.evaluation_score === 'number'
          ? ` · ${Math.round(ev.evaluation_score * 100)}%`
          : '';
      title.textContent = `${ACTIVITY_LABELS[ev.event_type] || formatConceptName(ev.event_type)}${outcome}`;
      const sub = document.createElement('small');
      sub.textContent = formatConceptName(ev.concept_id);
      body.append(title, sub);

      const time = document.createElement('time');
      time.dateTime = ev.timestamp;
      time.textContent = new Date(ev.timestamp).toLocaleString();
      li.append(dot, body, time);
      list.append(li);
    }
  }

  async function refresh() {
    const status = $('event-progress-status');
    if (status) status.textContent = 'Loading your verified learning history…';
    try {
      const events = await sendLearnerEvent.listStudentEvents();
      lastEvents = events;
      const summary = summarizeStudentEvents(events);
      renderKpis(summary);
      renderConceptPills(summary);
      renderConceptsBreakdown(summary);
      renderTimeline(events);

      if (status) {
        status.textContent = events.length
          ? `${events.length} recorded interaction${events.length === 1 ? '' : 's'} across ${summary.studiedConcepts.length} topic${summary.studiedConcepts.length === 1 ? '' : 's'}.`
          : 'No recorded activity yet. Generate a lesson or complete a practice set to build your learning profile.';
      }

      const targetConcept = (selectedConceptId && (summary.studiedConcepts.includes(selectedConceptId) || ROLE3_SUPPORTED_CONCEPTS.has(selectedConceptId)))
        ? selectedConceptId
        : summary.latestEvidenceConceptId || summary.studiedConcepts[0] || null;
      await renderConceptEvidence(targetConcept);
    } catch (error) {
      if (status) status.textContent = `Could not load learning activity: ${error.message}`;
      renderKpis(summarizeStudentEvents([]));
      await renderConceptEvidence(null);
    }
  }

  $('refresh-progress')?.addEventListener('click', () => void refresh());
  $('mastery-demo-run')?.addEventListener('click', async () => {
    const btn = $('mastery-demo-run');
    btn.disabled = true;
    await renderConceptEvidence(selectedConceptId);
    btn.disabled = false;
  });

  return {
    refresh,
    getEvents: () => lastEvents,
  };
}
