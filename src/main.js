import { TeachingController } from './teaching-controller.js';
import { BrowserSpeechProvider } from './voice-provider.js';
import { createEventClient } from './event-client.js';
import { createTeachingClient } from './teaching-client.js';
import { createActiveLessonState } from './active-lesson.js';
import {
  createGeneratedLesson,
  renderStepVisualDiagram,
  renderSubtitleHighlight,
} from './classroom-player.js';
import { createPracticeController } from './practice-ui.js';
import { createProgressController, formatConceptName } from './progress-ui.js';

const MASTERY_API_BASE_URL = (
  import.meta.env.VITE_MASTERY_API_BASE_URL || 'http://127.0.0.1:8000'
).replace(/\/+$/, '');

const sendLearnerEvent = createEventClient({ baseUrl: MASTERY_API_BASE_URL });
const teachingClient = createTeachingClient({ baseUrl: MASTERY_API_BASE_URL });
const speechProvider = new BrowserSpeechProvider();
const activeLessonState = createActiveLessonState();

const $ = (id) => document.getElementById(id);

let currentLesson = 0;
let speechUtterance = null;
let currentSubtitleText = '';
let activeAiTeaching = null;
let indexedDocuments = [];
let voiceVolume = 1;
let isMuted = false;

function conceptIdForQuestion(text) {
  return String(text || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_|_$/g, '')
    .slice(0, 128) || 'source_lesson';
}

function setStatus(title, sub, explicitState = null) {
  const statusEl = $('teacher-status');
  const subEl = $('teacher-substatus');
  if (statusEl) statusEl.textContent = title;
  if (subEl) subEl.textContent = sub;
  const badge = $('classroom-badge');
  if (!badge) return;
  const state = explicitState
    || (/thinking|searching/i.test(title)
      ? 'THINKING'
      : /listening/i.test(title)
        ? 'LISTENING'
        : /speaking/i.test(title)
          ? 'SPEAKING'
          : /paused/i.test(title)
            ? 'PAUSED'
            : /issue|unavailable|check/i.test(title)
              ? 'CHECK AUDIO'
              : 'READY');
  badge.dataset.state = state.toLowerCase();
  const icon = badge.querySelector('i');
  if (icon) badge.replaceChildren(icon, document.createTextNode(` ${state}`));
  else badge.textContent = state;
}

const voiceSelect = $('voice-select');
function availableEnglishVoices() {
  return speechProvider.voices().filter((voice) => /^en[-_]/i.test(voice.lang));
}
function voiceScore(voice) {
  const name = voice.name.toLowerCase();
  return (
    (/natural|neural|enhanced|premium|google|microsoft|aria|jenny|guy|david|samantha/.test(name) ? 4 : 0)
    + (/^en-us/i.test(voice.lang) ? 2 : 0)
    + (!voice.localService ? 1 : 0)
  );
}
function preferredVoice(voices) {
  return [...voices].sort((a, b) => voiceScore(b) - voiceScore(a))[0] || null;
}
function updateVoiceOptions() {
  if (!voiceSelect) return;
  const selected = voiceSelect.value;
  const voices = availableEnglishVoices();
  voiceSelect.replaceChildren(new Option('Automatic · clearest English voice', ''));
  voices.forEach((voice) => voiceSelect.add(new Option(`${voice.name} (${voice.lang})`, voice.name)));
  if (voices.some((voice) => voice.name === selected)) voiceSelect.value = selected;
}
if (speechProvider.supported) {
  updateVoiceOptions();
  speechProvider.onVoicesChanged(updateVoiceOptions);
}

function updateSubtitleVisibility(show, text = currentSubtitleText) {
  const container = $('spoken-subtitle-container');
  const box = $('spoken-subtitle');
  if (!container || !box) return;
  if (!show || !text) {
    container.hidden = true;
    box.replaceChildren();
    return;
  }
  container.hidden = false;
  renderSubtitleHighlight(box, text, -1);
}

function cancelSpeech() {
  speechProvider.stop();
  speechUtterance = null;
}

function makeSpeechFriendly(text) {
  return String(text || '')
    .replace(/\bReLU\(z\)\s*=\s*max\s*\(0,\s*z\)/gi, 'ReLU of z is the maximum of zero and z')
    .replace(/\bmax\s*\(0,\s*z\)/gi, 'the maximum of zero and z')
    .replace(/[xw]₁/g, (match) => `${match[0]} one`)
    .replace(/[xw]₂/g, (match) => `${match[0]} two`)
    .replace(/[xw]₃/g, (match) => `${match[0]} three`)
    .replace(/→/g, ' followed by ')
    .replace(/\*\*/g, '')
    .replace(/`/g, '');
}

function renderPlayerStepSegments(lesson, activeIndex) {
  const wrap = $('player-step-segments');
  if (!wrap) return;
  wrap.replaceChildren();
  const steps = lesson?.steps || [];
  steps.forEach((step, idx) => {
    const seg = document.createElement('button');
    seg.type = 'button';
    seg.className = 'step-segment-btn';
    seg.setAttribute('role', 'tab');
    seg.setAttribute('aria-selected', String(idx === activeIndex));
    seg.classList.toggle('is-active', idx === activeIndex);
    seg.classList.toggle('is-done', idx < activeIndex);
    seg.title = step.conceptTitle || `Step ${idx + 1}`;
    seg.setAttribute('aria-label', `Step ${idx + 1}: ${step.conceptTitle || 'Lesson step'}`);
    seg.addEventListener('click', () => {
      if (!teachingController?.lesson) return;
      const shouldSpeak = teachingController.state === 'speaking';
      teachingController.goToStep(idx, { autoSpeak: shouldSpeak });
    });
    wrap.append(seg);
  });
}

function renderPrimaryLessonBoard(lesson, step, stepIndex = 0) {
  const activeLesson = lesson || null;
  const steps = activeLesson?.steps || [];
  const total = Math.max(steps.length, 1);
  const current = Math.min(Math.max(stepIndex, 0), total - 1);

  $('visual-board-title').textContent = activeLesson?.title || 'Choose a topic to start learning';
  $('visual-board-step').textContent = step
    ? `STEP ${String(current + 1).padStart(2, '0')} / ${String(total).padStart(2, '0')}`
    : 'READY';
  $('visual-board-focus-title').textContent = step?.conceptTitle || 'Ready to learn';
  $('visual-board-caption').textContent = step
    ? `Step ${current + 1} of ${total}`
    : 'Select a study document and ask your tutor to generate a lesson.';

  const stageEl = $('lesson-player-stage');
  if (stageEl) {
    stageEl.classList.remove('is-step-entering');
    void stageEl.offsetWidth;
    stageEl.classList.add('is-step-entering');
  }

  $('visual-board-step-copy').textContent = step?.speech
    || activeLesson?.description
    || 'Pick a document in Study Materials or ask your virtual tutor in the sidebar to generate a step-by-step source-grounded lesson.';

  const list = $('visual-board-points');
  list.replaceChildren();
  for (const point of step?.keyPoints || []) {
    const item = document.createElement('li');
    item.textContent = point;
    list.append(item);
  }
  list.hidden = !list.childElementCount;

  const eqText = step?.equation || activeLesson?.board?.equation || '';
  const weText = step?.workedExample || '';
  const showFormulaGrid = Boolean(eqText || weText);
  $('stage-formula-grid').hidden = !showFormulaGrid;
  $('player-equation-card').hidden = !eqText;
  if (eqText) $('equation').textContent = eqText;
  $('player-worked-example-card').hidden = !weText;
  if (weText) $('player-worked-example').textContent = weText;

  const sourceBadge = $('player-source-badge');
  if (activeLesson?.sourceRefs?.length) {
    sourceBadge.hidden = false;
    sourceBadge.textContent = activeLesson.sourceRefs[0];
  } else {
    sourceBadge.hidden = true;
  }

  const progressBar = document.querySelector('.player-scrubber-wrap .board-progress');
  if (progressBar) {
    progressBar.setAttribute('aria-valuemax', String(total));
    progressBar.setAttribute('aria-valuenow', step ? String(current + 1) : '0');
  }
  $('visual-board-progress').style.width = `${step ? Math.round(((current + 1) / total) * 100) : 0}%`;

  renderPlayerStepSegments(activeLesson, current);
  renderStepVisualDiagram($('player-diagram-surface'), { lesson: activeLesson, step, stepIndex: current });
}

function updateActiveLessonDisplay(lesson, kind = 'generated') {
  $('active-lesson-kind').textContent = kind === 'generated' ? 'SOURCE-GROUNDED LESSON' : 'READY TO LEARN';
  $('active-topic-label').textContent = `LESSON · ${lesson.title}`;
}

function syncPlayPauseButton(state) {
  const icon = $('play-pause-icon');
  const label = $('play-pause-label');
  if (!icon || !label) return;
  if (state === 'speaking') {
    icon.textContent = '❚❚';
    label.textContent = 'Pause';
  } else if (state === 'paused') {
    icon.textContent = '▶';
    label.textContent = 'Resume';
  } else if (activeLessonState.current?.kind === 'generated') {
    icon.textContent = '▶';
    label.textContent = state === 'complete' ? 'Replay lesson' : 'Teach lesson';
  } else {
    icon.textContent = '▶';
    label.textContent = 'Teach lesson';
  }
}

function speakText(text, handlers = {}) {
  const spokenText = makeSpeechFriendly(text);
  currentSubtitleText = spokenText;
  updateSubtitleVisibility($('show-subtitles')?.checked, spokenText);

  if (!speechProvider.supported) {
    setStatus('Reading mode active', 'Voice playback is unavailable in this browser. Use step controls to read through the lesson.', 'READY');
    return;
  }

  const voices = availableEnglishVoices();
  const effectiveVolume = isMuted ? 0 : voiceVolume;
  const utterance = speechProvider.speak(spokenText, {
    voice: voices.find((v) => v.name === voiceSelect?.value) || preferredVoice(voices),
    rate: Number($('voice-rate')?.value || 0.92),
    pitch: 0.98,
    volume: effectiveVolume,
    onStart: () => {
      if (speechUtterance !== utterance) return;
      void sendLearnerEvent({ eventType: 'audio_started', conceptId: activeAiTeaching?.response?.concept_id || 'lesson' });
      $('tutor-avatar').dataset.state = isMuted ? 'idle' : 'speaking';
      $('tutor-avatar-caption').textContent = isMuted ? 'Muted · showing synchronized captions' : 'Explaining your lesson';
      updateSubtitleVisibility($('show-subtitles')?.checked, spokenText);
      const total = activeAiTeaching?.steps?.length || 1;
      const stepNum = (teachingController?.stepIndex || 0) + 1;
      setStatus(
        isMuted ? `Step ${stepNum} of ${total} (Muted)` : 'Your tutor is speaking…',
        `Step ${stepNum} of ${total} · Follow the board and subtitles below.`,
        isMuted ? 'READY' : 'SPEAKING',
      );
    },
    onBoundary: (event) => {
      if (speechUtterance !== utterance || event.name !== 'word') return;
      if ($('show-subtitles')?.checked) {
        $('spoken-subtitle-container').hidden = false;
        renderSubtitleHighlight($('spoken-subtitle'), spokenText, event.charIndex || 0);
      }
    },
    onEnd: () => {
      if (speechUtterance !== utterance) return;
      speechUtterance = null;
      if (handlers.onComplete) {
        if (activeAiTeaching?.response?.concept_id && teachingController) {
          void sendLearnerEvent({
            eventType: 'lesson_step_completed',
            conceptId: activeAiTeaching.response.concept_id,
            questionId: `step-${teachingController.stepIndex + 1}`,
          });
        }
        handlers.onComplete();
        return;
      }
      $('tutor-avatar').dataset.state = 'idle';
      $('tutor-avatar-caption').textContent = 'Ready to guide your lesson';
      setStatus('Explanation complete.', 'Ask a follow-up question or launch Practice when ready.', 'READY');
    },
    onError: () => {
      if (speechUtterance !== utterance) return;
      speechUtterance = null;
      $('tutor-avatar').dataset.state = 'paused';
      $('tutor-avatar-caption').textContent = 'Reading mode · audio paused';
      setStatus('Audio playback skipped', 'Use the step buttons to navigate through each teaching step.', 'PAUSED');
      handlers.onError?.();
    },
  });
  speechUtterance = utterance;
}

const teachingController = new TeachingController({
  speak: (text, handlers) => speakText(text, handlers),
  stopSpeech: cancelSpeech,
  pauseSpeech: () => speechProvider.pause(),
  resumeSpeech: () => speechProvider.resume(),
  showBoard: (_boardData, step) => {
    renderPrimaryLessonBoard(teachingController.lesson, step, teachingController.stepIndex);
  },
  onState: (state, lesson, stepIndex) => {
    const hasLesson = Boolean(lesson?.steps?.length);
    const active = ['speaking', 'paused', 'waiting', 'interrupted'].includes(state);
    $('prev-lesson-step').disabled = !hasLesson || stepIndex <= 0;
    $('next-lesson-step').disabled = !hasLesson || stepIndex >= (lesson?.steps?.length || 1) - 1 && !active;
    $('repeat-step').disabled = !hasLesson;
    $('stop-lesson').disabled = !active;
    $('resume-lesson').hidden = !['interrupted', 'waiting'].includes(state);
    $('step-count').textContent = hasLesson
      ? `Step ${Math.min(stepIndex + 1, lesson.steps.length)} / ${lesson.steps.length}`
      : 'READY';
    syncPlayPauseButton(state);

    if (state === 'speaking') {
      $('tutor-avatar').dataset.state = isMuted ? 'idle' : 'speaking';
      $('tutor-avatar-caption').textContent = isMuted ? 'Showing captions (muted)' : 'Explaining your lesson';
      if (activeAiTeaching?.response?.concept_id) {
        void sendLearnerEvent({
          eventType: 'lesson_step_viewed',
          conceptId: activeAiTeaching.response.concept_id,
          questionId: `step-${stepIndex + 1}`,
        });
      }
      setStatus(`Step ${stepIndex + 1} of ${lesson.steps.length}: ${lesson.title}`, 'Listen and watch the teaching board.', isMuted ? 'READY' : 'SPEAKING');
    } else if (state === 'paused') {
      $('tutor-avatar').dataset.state = 'paused';
      $('tutor-avatar-caption').textContent = 'Lesson paused';
      setStatus('Lesson paused.', 'Press Resume or browse steps at your own pace.', 'PAUSED');
    } else if (state === 'interrupted') {
      $('tutor-avatar').dataset.state = 'listening';
      $('tutor-avatar-caption').textContent = 'Listening to your question';
      setStatus('Your tutor is listening.', 'Ask your follow-up question, or press Resume when ready.', 'LISTENING');
    } else if (state === 'waiting') {
      $('tutor-avatar').dataset.state = 'listening';
      $('tutor-avatar-caption').textContent = 'Waiting for your response';
      setStatus('Your turn to think.', 'Reflect on the step, then press Resume.', 'LISTENING');
    } else if (state === 'complete') {
      $('tutor-avatar').dataset.state = 'idle';
      $('tutor-avatar-caption').textContent = 'Lesson finished';
      if (activeAiTeaching?.response?.concept_id) {
        void sendLearnerEvent({ eventType: 'lesson_completed', conceptId: activeAiTeaching.response.concept_id });
      }
      setStatus('Lesson complete!', 'Ask a follow-up question or click “Practice topic” to test what you learned.', 'READY');
    } else if (state === 'stopped') {
      $('tutor-avatar').dataset.state = 'idle';
      $('tutor-avatar-caption').textContent = 'Ready to guide your lesson';
      setStatus('Lesson stopped.', 'Press Teach lesson or click any step to continue.', 'READY');
    } else if (state === 'error') {
      $('tutor-avatar').dataset.state = 'paused';
      $('tutor-avatar-caption').textContent = 'Text-only reading mode';
      setStatus('Text mode ready', 'Audio could not start here, so you can read and step through every slide freely.', 'PAUSED');
    }
  },
});

function startGeneratedTeaching(response, { autoPlay = true } = {}) {
  const generated = createGeneratedLesson(response);
  activeAiTeaching = generated;
  activeLessonState.selectGenerated(generated, response);
  updateActiveLessonDisplay(generated, 'generated');
  teachingController.stop();
  if (autoPlay) {
    teachingController.start(generated, currentLesson, 0);
  } else {
    teachingController.lesson = generated;
    teachingController.stepIndex = 0;
    teachingController.state = 'paused';
    renderPrimaryLessonBoard(generated, generated.steps[0], 0);
    syncPlayPauseButton('paused');
    $('prev-lesson-step').disabled = true;
    $('next-lesson-step').disabled = generated.steps.length <= 1;
    $('repeat-step').disabled = false;
    $('step-count').textContent = `Step 1 / ${generated.steps.length}`;
  }
}

function renderTeachingApiResponse(response) {
  const panel = $('teaching-ai-output');
  panel.replaceChildren();
  panel.hidden = false;

  const badge = document.createElement('div');
  badge.className = `ai-result-status${response.insufficient_context ? ' is-warning' : ''}`;
  badge.textContent = response.insufficient_context
    ? 'No matching passage found in the selected source.'
    : `Grounded in ${response.sources?.length || 0} cited passage${response.sources?.length === 1 ? '' : 's'}`;
  panel.append(badge);

  if (response.insufficient_context) {
    const note = document.createElement('p');
    note.textContent = 'Choose a different PDF or switch to "All indexed documents" and try again.';
    panel.append(note);
    return;
  }

  if (response.sources?.length) {
    const details = document.createElement('details');
    details.className = 'sources-drawer';
    const summary = document.createElement('summary');
    summary.textContent = `View cited sources (${response.sources.length})`;
    details.append(summary);

    const list = document.createElement('ul');
    list.className = 'ai-sources-list';
    for (const source of response.sources) {
      const item = document.createElement('li');
      const label = document.createElement('strong');
      label.textContent = `${source.document_name} · Page ${source.page_number}`;
      const excerpt = document.createElement('p');
      excerpt.textContent = source.excerpt;
      item.append(label, excerpt);
      list.append(item);
    }
    details.append(list);
    panel.append(details);
  }
}

// Navigation
function setActiveView(name) {
  const previous = document.querySelector('.nav-item.active')?.dataset.panel;
  if (previous === 'learn' && name !== 'learn' && activeAiTeaching?.response?.concept_id) {
    void sendLearnerEvent({ eventType: 'lesson_navigated_away', conceptId: activeAiTeaching.response.concept_id });
  }
  const views = {
    learn: 'learn-view',
    practice: 'practice-view',
    materials: 'materials-view',
    progress: 'progress-view',
  };
  for (const [key, id] of Object.entries(views)) {
    const el = $(id);
    if (el) el.hidden = key !== name;
  }
  document.querySelectorAll('.nav-item').forEach((item) => {
    const active = item.dataset.panel === name;
    item.classList.toggle('active', active);
    if (active) item.setAttribute('aria-current', 'page');
    else item.removeAttribute('aria-current');
  });
  if (name === 'progress') void progressController.refresh();
  if (name === 'materials') void refreshDocumentLibrary();
  if (name === 'practice') void practiceController.refreshEligibility();
}

const progressController = createProgressController({
  teachingClient,
  sendLearnerEvent,
  onNavigateView: setActiveView,
});

const practiceController = createPracticeController({
  teachingClient,
  sendLearnerEvent,
  conceptIdForQuestion,
  getActiveLesson: () => activeAiTeaching,
  getDocuments: () => indexedDocuments,
  onNavigateView: setActiveView,
  onRefreshProgress: () => progressController.refresh(),
});

function refreshQuickTopicChips() {
  const topics = [];
  if (activeAiTeaching?.title) topics.push(activeAiTeaching.title);
  topics.push('Multiplying by 9 shortcut', 'Distributive multiplication 16 × 15', 'Artificial neuron', 'Activation function');
  const unique = [...new Set(topics)].slice(0, 4);

  const classroomStrip = $('classroom-quick-topics');
  if (classroomStrip) {
    classroomStrip.replaceChildren();
    unique.forEach((topic) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'topic-chip';
      btn.textContent = topic;
      btn.addEventListener('click', () => {
        $('student-question').value = `Explain ${topic}`;
        $('student-question').focus();
      });
      classroomStrip.append(btn);
    });
  }
  practiceController.updateQuickTopics(unique);
}

// Classroom Mode Tabs (Teach vs Ask Follow-up)
document.querySelectorAll('.tutor-mode-tab').forEach((tab) => {
  tab.addEventListener('click', () => {
    const mode = tab.dataset.mode;
    $('teaching-mode').value = mode;
    document.querySelectorAll('.tutor-mode-tab').forEach((t) => {
      const active = t === tab;
      t.classList.toggle('active', active);
      t.setAttribute('aria-selected', String(active));
    });
    const submitBtn = $('generate-ai-teaching');
    if (submitBtn) submitBtn.textContent = mode === 'ask' ? 'Ask Tutor' : 'Generate & Teach';
    $('student-question').placeholder = mode === 'ask'
      ? 'Ask a follow-up question about this lesson or source…'
      : 'e.g. Explain multiplying by 15 using 16 × 15, or another source topic…';
    if (mode === 'ask' && teachingController.state === 'speaking') {
      teachingController.interrupt();
    }
  });
});

// Generate / Ask Tutor
$('generate-ai-teaching')?.addEventListener('click', async () => {
  const button = $('generate-ai-teaching');
  const status = $('teaching-ai-status');
  const panel = $('teaching-ai-output');
  const mode = $('teaching-mode').value || 'explain';
  const question = $('student-question').value.trim();

  if (!question) {
    status.textContent = mode === 'ask' ? 'Type a follow-up question first.' : 'Enter a topic to teach first.';
    status.classList.add('is-error');
    $('student-question').focus();
    return;
  }

  status.classList.remove('is-error');
  button.disabled = true;
  button.textContent = mode === 'ask' ? 'Thinking…' : 'Preparing lesson…';
  panel.hidden = true;
  $('tutor-avatar').dataset.state = 'thinking';
  $('tutor-avatar-caption').textContent = 'Searching study materials…';
  setStatus('Thinking…', 'Searching your indexed PDFs and preparing a source-grounded explanation.', 'THINKING');
  status.textContent = 'Searching indexed passages and asking local Qwen3:4b…';

  try {
    const response = await teachingClient.generate({
      conceptId: conceptIdForQuestion(question),
      mode,
      question,
      documentId: $('lesson-source-select').value || null,
    });

    renderTeachingApiResponse(response);
    if (response.insufficient_context) {
      $('tutor-avatar').dataset.state = 'idle';
      $('tutor-avatar-caption').textContent = 'Need a matching source passage';
      setStatus('Source context needed', 'Try picking a different document or phrasing your topic differently.', 'READY');
      status.textContent = 'The selected source did not contain enough relevant passages.';
      return;
    }

    status.textContent = `Ready · ${response.sources.length} cited source${response.sources.length === 1 ? '' : 's'} · ${response.generation_mode}`;
    void sendLearnerEvent({ eventType: 'lesson_opened', conceptId: response.concept_id });
    startGeneratedTeaching(response, { autoPlay: true });
    refreshQuickTopicChips();
  } catch (error) {
    $('tutor-avatar').dataset.state = 'idle';
    $('tutor-avatar-caption').textContent = 'Ready to retry';
    setStatus('Could not reach local AI tutor', error.message, 'CHECK AUDIO');
    status.classList.add('is-error');
    status.textContent = `Tutor unavailable: ${error.message}`;
  } finally {
    button.disabled = false;
    button.textContent = mode === 'ask' ? 'Ask Tutor' : 'Generate & Teach';
  }
});

// Player Controls
$('start-lesson')?.addEventListener('click', () => {
  if (activeLessonState.current?.kind !== 'generated') {
    $('teaching-ai-status').textContent = 'Enter a topic in the Virtual Tutor sidebar and click Generate & Teach to begin.';
    $('student-question').focus();
    return;
  }
  const conceptId = activeAiTeaching?.response?.concept_id || 'lesson';
  if (teachingController.state === 'speaking') {
    void sendLearnerEvent({ eventType: 'audio_paused', conceptId });
    teachingController.pause();
  } else if (teachingController.state === 'paused') {
    void sendLearnerEvent({ eventType: 'audio_resumed', conceptId });
    if (speechUtterance) {
      teachingController.resume();
    } else {
      teachingController.repeatStep();
    }
  } else if (['interrupted', 'waiting'].includes(teachingController.state)) {
    void sendLearnerEvent({ eventType: 'audio_resumed', conceptId });
    teachingController.resume();
  } else {
    startGeneratedTeaching(activeLessonState.current.response, { autoPlay: true });
  }
});

$('prev-lesson-step')?.addEventListener('click', () => teachingController.previousStep());
$('next-lesson-step')?.addEventListener('click', () => teachingController.nextStep());
$('repeat-step')?.addEventListener('click', () => {
  void sendLearnerEvent({ eventType: 'audio_replayed', conceptId: activeAiTeaching?.response?.concept_id || 'lesson' });
  teachingController.repeatStep();
});
$('stop-lesson')?.addEventListener('click', () => teachingController.stop());
$('resume-lesson')?.addEventListener('click', () => {
  void sendLearnerEvent({ eventType: 'audio_resumed', conceptId: activeAiTeaching?.response?.concept_id || 'lesson' });
  teachingController.resume();
});

$('open-practice-from-lesson')?.addEventListener('click', () => {
  practiceController.openFromLesson(
    activeAiTeaching?.title || '',
    $('lesson-source-select').value || null,
  );
  setActiveView('practice');
});

// Subtitles CC toggle & settings popover sync
function syncSubtitleControls(checked) {
  $('show-subtitles').checked = checked;
  const ccBtn = $('toggle-subtitles');
  if (ccBtn) {
    ccBtn.classList.toggle('active', checked);
    ccBtn.setAttribute('aria-pressed', String(checked));
  }
  updateSubtitleVisibility(checked, currentSubtitleText);
}

$('toggle-subtitles')?.addEventListener('click', () => {
  syncSubtitleControls(!$('show-subtitles').checked);
});
$('show-subtitles')?.addEventListener('change', (e) => {
  syncSubtitleControls(e.target.checked);
});

// Volume / Mute controls
function syncVolumeUi() {
  const effectiveMuted = isMuted || voiceVolume === 0;
  $('volume-icon-on').hidden = effectiveMuted;
  $('volume-icon-off').hidden = !effectiveMuted;
  $('mute-toggle').setAttribute('aria-pressed', String(effectiveMuted));
  $('voice-volume').value = String(isMuted ? 0 : voiceVolume);
}

$('mute-toggle')?.addEventListener('click', () => {
  isMuted = !isMuted;
  if (!isMuted && voiceVolume === 0) voiceVolume = 0.85;
  syncVolumeUi();
  if (teachingController.state === 'speaking') {
    teachingController.repeatStep();
  }
});

$('voice-volume')?.addEventListener('input', (e) => {
  const val = Number(e.target.value);
  voiceVolume = val;
  isMuted = val === 0;
  syncVolumeUi();
  if (teachingController.state === 'speaking') {
    teachingController.repeatStep();
  }
});

// Settings Popover
const settingsToggle = $('player-settings-toggle');
const settingsPopover = $('player-settings-popover');
settingsToggle?.addEventListener('click', (e) => {
  e.stopPropagation();
  const nextHidden = !settingsPopover.hidden;
  settingsPopover.hidden = nextHidden;
  settingsToggle.setAttribute('aria-expanded', String(!nextHidden));
});
document.addEventListener('click', (e) => {
  if (settingsPopover && !settingsPopover.hidden && !settingsPopover.contains(e.target) && e.target !== settingsToggle) {
    settingsPopover.hidden = true;
    settingsToggle?.setAttribute('aria-expanded', 'false');
  }
});
$('voice-rate')?.addEventListener('input', (e) => {
  $('voice-rate-value').textContent = `${Number(e.target.value).toFixed(2)}×`;
});

// Study Materials Library
async function refreshDocumentLibrary() {
  const status = $('document-library-status');
  const selects = ['indexed-document-select', 'lesson-source-select', 'practice-source-select'].map((id) => $(id));
  const selectedValues = selects.map((item) => item?.value || '');
  if (status) status.textContent = 'Loading indexed lesson documents…';

  try {
    const documents = await teachingClient.listDocuments();
    indexedDocuments = documents;

    selects.forEach((item, idx) => {
      if (!item) return;
      item.replaceChildren(new Option('All indexed documents', ''));
      documents.forEach((doc) => {
        item.add(new Option(`${doc.filename} · ${doc.page_count} pages`, doc.document_id));
      });
      if ([...item.options].some((opt) => opt.value === selectedValues[idx])) {
        item.value = selectedValues[idx];
      }
    });

    const list = $('document-list');
    list.replaceChildren();

    if (!documents.length) {
      const empty = document.createElement('li');
      empty.className = 'empty-list-item';
      empty.textContent = 'No study PDFs indexed yet. Upload a text-based PDF on the left to begin.';
      list.append(empty);
    } else {
      const activeDocId = $('indexed-document-select')?.value || '';
      documents.forEach((doc) => {
        const li = document.createElement('li');
        li.className = `document-card-item${activeDocId === doc.document_id ? ' is-selected' : ''}`;

        const info = document.createElement('div');
        info.className = 'document-list-details';
        const nameRow = document.createElement('div');
        nameRow.className = 'document-name-row';
        const name = document.createElement('strong');
        name.textContent = doc.filename;
        nameRow.append(name);
        if (activeDocId === doc.document_id) {
          const badge = document.createElement('span');
          badge.className = 'availability-pill is-ready';
          badge.textContent = 'Active';
          nameRow.append(badge);
        }
        const meta = document.createElement('small');
        meta.textContent = `${doc.page_count} page${doc.page_count === 1 ? '' : 's'} · ${doc.chunk_count} indexed passages`;
        info.append(nameRow, meta);

        const actions = document.createElement('div');
        actions.className = 'document-item-actions';

        const selectBtn = document.createElement('button');
        selectBtn.type = 'button';
        selectBtn.className = 'secondary-button compact-button';
        selectBtn.textContent = activeDocId === doc.document_id ? 'Selected' : 'Select';
        selectBtn.addEventListener('click', () => {
          selects.forEach((s) => {
            if (s) s.value = doc.document_id;
          });
          if (status) status.textContent = `${doc.filename} selected across Classroom and Practice.`;
          void refreshDocumentLibrary();
        });

        const teachBtn = document.createElement('button');
        teachBtn.type = 'button';
        teachBtn.className = 'primary-button compact-button';
        teachBtn.textContent = 'Teach';
        teachBtn.addEventListener('click', () => {
          selects.forEach((s) => {
            if (s) s.value = doc.document_id;
          });
          setActiveView('learn');
          $('student-question').focus();
        });

        actions.append(selectBtn, teachBtn);
        li.append(info, actions);
        list.append(li);
      });
    }

    if (status) {
      status.classList.remove('is-error');
      status.textContent = documents.length
        ? `${documents.length} indexed PDF${documents.length === 1 ? '' : 's'} ready for local teaching and practice.`
        : 'No indexed PDFs yet. Add a course PDF to start.';
    }
  } catch (error) {
    if (status) {
      status.classList.add('is-error');
      status.textContent = `Document library unavailable: ${error.message}`;
    }
  }
}

$('refresh-documents')?.addEventListener('click', () => void refreshDocumentLibrary());

function syncSourceSelects(sourceId) {
  for (const id of ['indexed-document-select', 'lesson-source-select', 'practice-source-select']) {
    const el = $(id);
    if (el && el.value !== sourceId) el.value = sourceId;
  }
}
$('indexed-document-select')?.addEventListener('change', (e) => {
  syncSourceSelects(e.target.value);
  void refreshDocumentLibrary();
});
$('lesson-source-select')?.addEventListener('change', (e) => syncSourceSelects(e.target.value));
$('practice-source-select')?.addEventListener('change', (e) => syncSourceSelects(e.target.value));

const fileInput = $('indexed-pdf-upload');
const fileLabel = $('selected-file-label');
const dropzone = $('pdf-dropzone');

fileInput?.addEventListener('change', () => {
  const file = fileInput.files?.[0];
  if (fileLabel) fileLabel.textContent = file ? `${file.name} (${Math.max(1, Math.round(file.size / 1024))} KB)` : 'No file chosen';
});

if (dropzone && fileInput) {
  ['dragenter', 'dragover'].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.add('is-dragover');
    });
  });
  ['dragleave', 'drop'].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.remove('is-dragover');
    });
  });
  dropzone.addEventListener('drop', (e) => {
    const dropped = e.dataTransfer?.files?.[0];
    if (dropped && typeof DataTransfer !== 'undefined') {
      const dt = new DataTransfer();
      dt.items.add(dropped);
      fileInput.files = dt.files;
      fileInput.dispatchEvent(new Event('change'));
    }
  });
}

$('upload-indexed-document')?.addEventListener('click', async () => {
  const file = fileInput?.files?.[0];
  const button = $('upload-indexed-document');
  const status = $('document-library-status');
  if (!file) {
    status.textContent = 'Choose a PDF file first to add it to the local library.';
    return;
  }
  const existing = indexedDocuments.find((doc) => doc.filename === file.name);
  if (existing) {
    syncSourceSelects(existing.document_id);
    fileInput.value = '';
    if (fileLabel) fileLabel.textContent = 'No file chosen';
    status.classList.remove('is-error');
    status.textContent = `${file.name} is already indexed and selected. No duplicate upload was made.`;
    void refreshDocumentLibrary();
    return;
  }

  button.disabled = true;
  button.textContent = 'Indexing PDF…';
  status.classList.remove('is-error');
  status.textContent = `Extracting and indexing ${file.name} locally…`;

  try {
    const doc = await teachingClient.uploadDocument(file);
    await refreshDocumentLibrary();
    syncSourceSelects(doc.document_id);
    fileInput.value = '';
    if (fileLabel) fileLabel.textContent = 'No file chosen';
    status.textContent = `${doc.filename} is ready · ${doc.page_count} pages indexed.`;
  } catch (error) {
    status.classList.add('is-error');
    status.textContent = `PDF could not be added: ${error.message}`;
  } finally {
    button.disabled = false;
    button.textContent = 'Add PDF to library';
  }
});

// Backend health indicator
async function checkBackendHealth() {
  const dot = $('backend-status-dot');
  const label = $('backend-status-label');
  try {
    const health = await teachingClient.checkHealth();
    if (dot) dot.dataset.state = health?.status === 'healthy' ? 'ready' : 'error';
    if (label) label.textContent = health?.status === 'healthy' ? 'Classroom ready' : 'Check backend';
  } catch {
    if (dot) dot.dataset.state = 'error';
    if (label) label.textContent = 'Backend offline';
  }
}

document.querySelectorAll('.nav-item').forEach((button) => {
  button.addEventListener('click', () => setActiveView(button.dataset.panel));
});

// Initial bootstrap state
renderPrimaryLessonBoard(null, null, 0);
refreshQuickTopicChips();
syncVolumeUi();
void checkBackendHealth();
void refreshDocumentLibrary();
void practiceController.refreshEligibility();
