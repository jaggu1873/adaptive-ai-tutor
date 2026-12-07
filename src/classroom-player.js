function createSvgElement(tag, attrs = {}, textContent = null) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) {
    el.setAttribute(key, String(value));
  }
  if (textContent !== null) el.textContent = textContent;
  return el;
}

export function formatConceptTitle(conceptId) {
  return String(conceptId || 'Lesson')
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function createGeneratedLesson(response) {
  const content = response.content || {};
  const steps = [];
  const sourceRefs = (response.sources || []).map(
    (source) => `${source.document_name} · p.${source.page_number}`,
  );
  const equation = content.worked_example || content.key_idea || '';

  if (content.answer) {
    steps.push({
      conceptTitle: 'Direct Answer',
      speech: content.answer,
      keyPoints: [],
      equation: '',
      workedExample: '',
      gesture: 'explaining',
    });
  } else if (content.key_idea) {
    steps.push({
      conceptTitle: 'Core Idea',
      speech: content.key_idea,
      keyPoints: [],
      equation: content.key_idea,
      workedExample: content.worked_example || '',
      gesture: 'pointing',
    });
  }

  if (Array.isArray(content.steps)) {
    content.steps.forEach((speech, index) => {
      steps.push({
        conceptTitle: `Step ${index + 1}`,
        speech,
        keyPoints: [],
        equation: content.key_idea || '',
        workedExample: content.worked_example || '',
        gesture: index === 0 ? 'pointing' : 'explaining',
      });
    });
  }

  if (content.explanation && content.explanation !== steps.at(-1)?.speech) {
    steps.push({
      conceptTitle: 'How It Connects',
      speech: content.explanation,
      keyPoints: [],
      equation: content.key_idea || '',
      workedExample: content.worked_example || '',
      gesture: 'explaining',
    });
  }

  if (content.worked_example && !content.answer) {
    steps.push({
      conceptTitle: 'Worked Example',
      speech: `Let us walk through the example: ${content.worked_example}`,
      keyPoints: content.common_mistake ? [`Watch out: ${content.common_mistake}`] : [],
      equation: content.key_idea || '',
      workedExample: content.worked_example,
      commonMistake: content.common_mistake || '',
      gesture: 'pointing',
    });
  }

  if (!steps.length) {
    steps.push({
      conceptTitle: 'Overview',
      speech: content.explanation || 'Review the retrieved source passages to begin.',
      keyPoints: [],
      equation: '',
      workedExample: '',
      gesture: 'explaining',
    });
  }

  return {
    title: formatConceptTitle(response.concept_id),
    description: content.explanation || '',
    board: {
      title: formatConceptTitle(response.concept_id),
      subtitle: 'Grounded in your indexed course material',
      equation,
      note: sourceRefs.join(' · ') || 'Source-grounded lesson',
      kind: 'ai',
    },
    steps,
    sourceRefs,
    response,
  };
}

export function splitSentences(text) {
  const matches = String(text || '').match(/[^.!?]+(?:[.!?]+|$)/g);
  return (matches || []).map((s) => s.trim()).filter(Boolean);
}

export function renderSubtitleHighlight(element, fullText, charIndex = -1) {
  if (!element) return;
  const text = String(fullText || '').trim();
  if (!text) {
    element.replaceChildren();
    return;
  }
  const sentences = splitSentences(text);
  if (sentences.length <= 1 || charIndex < 0) {
    const span = document.createElement('span');
    span.className = 'subtitle-sentence is-active';
    span.textContent = text;
    element.replaceChildren(span);
    return;
  }

  let cursor = 0;
  let activeSentence = sentences[0];
  for (const sentence of sentences) {
    const start = text.indexOf(sentence, cursor);
    const end = start >= 0 ? start + sentence.length : cursor + sentence.length;
    if (charIndex <= end || sentence === sentences.at(-1)) {
      activeSentence = sentence;
      break;
    }
    cursor = end;
  }

  const fragment = document.createDocumentFragment();
  const prevIndex = sentences.indexOf(activeSentence) - 1;
  if (prevIndex >= 0) {
    const prevSpan = document.createElement('span');
    prevSpan.className = 'subtitle-sentence is-past';
    prevSpan.textContent = `${sentences[prevIndex]} `;
    fragment.append(prevSpan);
  }
  const activeSpan = document.createElement('span');
  activeSpan.className = 'subtitle-sentence is-active';
  activeSpan.textContent = activeSentence;
  fragment.append(activeSpan);
  element.replaceChildren(fragment);
}

function buildNeuronDiagram() {
  const svg = createSvgElement('svg', { viewBox: '0 0 320 220', class: 'concept-diagram-svg', role: 'img', 'aria-label': 'Artificial neuron diagram' });
  const nodes = [
    { x: 46, y: 48, label: 'x₁' },
    { x: 46, y: 110, label: 'x₂' },
    { x: 46, y: 172, label: 'x₃' },
  ];
  nodes.forEach((n, idx) => {
    svg.append(
      createSvgElement('line', { x1: n.x + 20, y1: n.y, x2: 140, y2: 110, stroke: 'currentColor', 'stroke-opacity': '0.35', 'stroke-width': '2.2' }),
      createSvgElement('circle', { cx: n.x, cy: n.y, r: 20, class: 'diag-node-input' }),
      createSvgElement('text', { x: n.x, y: n.y + 5, 'text-anchor': 'middle', class: 'diag-label' }, n.label),
      createSvgElement('text', { x: 95, y: n.y + (idx === 0 ? 12 : idx === 2 ? -8 : -6), 'text-anchor': 'middle', class: 'diag-sub' }, `w${idx + 1}`),
    );
  });
  svg.append(
    createSvgElement('line', { x1: 186, y1: 110, x2: 248, y2: 110, stroke: 'currentColor', 'stroke-opacity': '0.5', 'stroke-width': '2.5' }),
    createSvgElement('circle', { cx: 162, cy: 110, r: 28, class: 'diag-node-core' }),
    createSvgElement('text', { x: 162, y: 106, 'text-anchor': 'middle', class: 'diag-label-strong' }, 'Σ + b'),
    createSvgElement('text', { x: 162, y: 123, 'text-anchor': 'middle', class: 'diag-sub' }, 'f(z)'),
    createSvgElement('rect', { x: 248, y: 88, width: 52, height: 44, rx: 12, class: 'diag-node-output' }),
    createSvgElement('text', { x: 274, y: 115, 'text-anchor': 'middle', class: 'diag-label-strong' }, 'ŷ'),
  );
  return svg;
}

function buildActivationDiagram() {
  const svg = createSvgElement('svg', { viewBox: '0 0 320 220', class: 'concept-diagram-svg', role: 'img', 'aria-label': 'Activation function curve' });
  svg.append(
    createSvgElement('line', { x1: 40, y1: 170, x2: 290, y2: 170, stroke: 'currentColor', 'stroke-opacity': '0.35', 'stroke-width': '2' }),
    createSvgElement('line', { x1: 160, y1: 30, x2: 160, y2: 190, stroke: 'currentColor', 'stroke-opacity': '0.35', 'stroke-width': '2' }),
    createSvgElement('polyline', { points: '55,170 160,170 275,55', fill: 'none', class: 'diag-curve-primary', 'stroke-width': '3.5', 'stroke-linecap': 'round' }),
    createSvgElement('path', { d: 'M55 166 C 125 166, 155 112, 160 105 C 165 98, 195 44, 275 44', fill: 'none', class: 'diag-curve-secondary', 'stroke-width': '2.5', 'stroke-dasharray': '5 4' }),
    createSvgElement('text', { x: 246, y: 80, class: 'diag-label-strong' }, 'ReLU'),
    createSvgElement('text', { x: 218, y: 38, class: 'diag-sub' }, 'Sigmoid'),
    createSvgElement('text', { x: 282, y: 186, class: 'diag-sub' }, 'z'),
  );
  return svg;
}

function buildBackpropDiagram() {
  const svg = createSvgElement('svg', { viewBox: '0 0 320 220', class: 'concept-diagram-svg', role: 'img', 'aria-label': 'Forward and backward pass flow' });
  svg.append(
    createSvgElement('rect', { x: 24, y: 54, width: 76, height: 42, rx: 10, class: 'diag-node-input' }),
    createSvgElement('text', { x: 62, y: 79, 'text-anchor': 'middle', class: 'diag-label' }, 'Layer'),
    createSvgElement('rect', { x: 122, y: 54, width: 76, height: 42, rx: 10, class: 'diag-node-core' }),
    createSvgElement('text', { x: 160, y: 79, 'text-anchor': 'middle', class: 'diag-label-strong' }, 'Output'),
    createSvgElement('rect', { x: 220, y: 54, width: 76, height: 42, rx: 10, class: 'diag-node-output' }),
    createSvgElement('text', { x: 258, y: 79, 'text-anchor': 'middle', class: 'diag-label-strong' }, 'Loss'),
    createSvgElement('path', { d: 'M 100 75 L 122 75 M 198 75 L 220 75', stroke: 'currentColor', 'stroke-width': '2.5' }),
    createSvgElement('path', { d: 'M 258 106 C 258 164, 62 164, 62 106', fill: 'none', class: 'diag-curve-primary', 'stroke-width': '3', 'stroke-dasharray': '6 4' }),
    createSvgElement('text', { x: 160, y: 168, 'text-anchor': 'middle', class: 'diag-label-strong' }, '← Gradient Update (∂L/∂w)'),
  );
  return svg;
}

function buildNineShortcutDiagram() {
  const svg = createSvgElement('svg', { viewBox: '0 0 320 220', class: 'concept-diagram-svg', role: 'img', 'aria-label': 'Multiply by 10 minus original number model' });
  svg.append(
    createSvgElement('rect', { x: 28, y: 42, width: 204, height: 68, rx: 12, class: 'diag-node-core' }),
    createSvgElement('rect', { x: 232, y: 42, width: 60, height: 68, rx: 12, class: 'diag-node-highlight' }),
    createSvgElement('text', { x: 130, y: 80, 'text-anchor': 'middle', class: 'diag-label-strong' }, 'n × 9'),
    createSvgElement('text', { x: 262, y: 80, 'text-anchor': 'middle', class: 'diag-label' }, '- n'),
    createSvgElement('text', { x: 160, y: 146, 'text-anchor': 'middle', class: 'diag-label' }, 'Full block = n × 10'),
    createSvgElement('text', { x: 160, y: 170, 'text-anchor': 'middle', class: 'diag-sub' }, 'Multiply by 10, then subtract one group of n'),
  );
  return svg;
}

function buildDistributiveDiagram(text) {
  const match = String(text || '').match(/(\d+)\s*[×*x]\s*\(\s*(\d+)\s*\+\s*(\d+)\s*\)/i);
  const left = match?.[1] || 'a';
  const part1 = match?.[2] || '10';
  const part2 = match?.[3] || 'b';
  const svg = createSvgElement('svg', { viewBox: '0 0 320 220', class: 'concept-diagram-svg', role: 'img', 'aria-label': 'Split factor area model' });
  svg.append(
    createSvgElement('text', { x: 112, y: 38, 'text-anchor': 'middle', class: 'diag-label-strong' }, part1),
    createSvgElement('text', { x: 238, y: 38, 'text-anchor': 'middle', class: 'diag-label-strong' }, `+ ${part2}`),
    createSvgElement('text', { x: 22, y: 108, 'text-anchor': 'middle', class: 'diag-label-strong' }, left),
    createSvgElement('rect', { x: 42, y: 50, width: 140, height: 104, rx: 10, class: 'diag-node-core' }),
    createSvgElement('rect', { x: 188, y: 50, width: 100, height: 104, rx: 10, class: 'diag-node-output' }),
    createSvgElement('text', { x: 112, y: 106, 'text-anchor': 'middle', class: 'diag-label-strong' }, `${left} × ${part1}`),
    createSvgElement('text', { x: 238, y: 106, 'text-anchor': 'middle', class: 'diag-label-strong' }, `${left} × ${part2}`),
    createSvgElement('text', { x: 165, y: 184, 'text-anchor': 'middle', class: 'diag-sub' }, 'Add both partial products together'),
  );
  return svg;
}

function buildStepJourneyDiagram(lesson, stepIndex) {
  const steps = lesson?.steps || [];
  const count = Math.max(steps.length, 1);
  const svg = createSvgElement('svg', { viewBox: '0 0 320 220', class: 'concept-diagram-svg', role: 'img', 'aria-label': 'Lesson step progress visual' });
  const visible = steps.slice(0, 5);
  const startY = 34;
  const gap = visible.length > 1 ? 150 / Math.min(visible.length, 4) : 40;
  visible.forEach((item, idx) => {
    const y = startY + idx * Math.min(gap, 38);
    const active = idx === stepIndex;
    const done = idx < stepIndex;
    if (idx < visible.length - 1) {
      svg.append(createSvgElement('line', { x1: 38, y1: y + 12, x2: 38, y2: y + Math.min(gap, 38) - 12, stroke: 'currentColor', 'stroke-opacity': done ? '0.65' : '0.2', 'stroke-width': '2' }));
    }
    svg.append(
      createSvgElement('circle', { cx: 38, cy: y, r: 12, class: active ? 'diag-node-core' : done ? 'diag-node-output' : 'diag-node-input' }),
      createSvgElement('text', { x: 38, y: y + 4, 'text-anchor': 'middle', class: 'diag-sub-strong' }, String(idx + 1)),
      createSvgElement('text', { x: 62, y: y + 4, class: active ? 'diag-label-strong' : 'diag-sub' }, `${item.conceptTitle || `Step ${idx + 1}`}`.slice(0, 28)),
    );
  });
  if (!steps.length) {
    svg.append(createSvgElement('text', { x: 160, y: 112, 'text-anchor': 'middle', class: 'diag-sub' }, `${count} step ready`));
  }
  return svg;
}

export function renderStepVisualDiagram(container, { lesson, step, stepIndex = 0 }) {
  if (!container) return;
  container.replaceChildren();
  const contextText = `${lesson?.title || ''} ${step?.conceptTitle || ''} ${step?.speech || ''} ${step?.workedExample || ''}`.toLowerCase();

  const header = document.createElement('div');
  header.className = 'diagram-header';
  const kicker = document.createElement('span');
  kicker.className = 'card-micro-label';
  kicker.textContent = 'VISUAL MODEL';
  header.append(kicker);

  let svg;
  if (/n\s*[×*x]\s*9|multiply.*9|nine/.test(contextText)) {
    svg = buildNineShortcutDiagram();
  } else if (/\(\s*\d+\s*\+\s*\d+\s*\)|distribut|partial product/.test(contextText)) {
    svg = buildDistributiveDiagram(step?.workedExample || step?.speech || lesson?.description);
  } else if (/activation|relu|sigmoid/.test(contextText)) {
    svg = buildActivationDiagram();
  } else if (/backprop|gradient/.test(contextText)) {
    svg = buildBackpropDiagram();
  } else if (/neuron|weight|bias/.test(contextText)) {
    svg = buildNeuronDiagram();
  } else {
    svg = buildStepJourneyDiagram(lesson, stepIndex);
  }

  container.append(header, svg);
}
