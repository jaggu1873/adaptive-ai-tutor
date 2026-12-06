const MOUTH_SHAPES = new Map([
  ['a', 'open'],
  ['e', 'wide'],
  ['i', 'wide'],
  ['y', 'wide'],
  ['o', 'round'],
  ['u', 'round'],
  ['w', 'round'],
  ['q', 'round'],
  ['m', 'closed'],
  ['b', 'closed'],
  ['p', 'closed'],
  ['f', 'teeth'],
  ['v', 'teeth'],
]);

export function mouthShapesForWord(word) {
  const shapes = [];
  for (const character of String(word || '').toLowerCase()) {
    const shape = MOUTH_SHAPES.get(character) || 'open';
    if (shapes[shapes.length - 1] !== shape) shapes.push(shape);
  }
  return shapes.length ? shapes.slice(0, 8) : ['open'];
}

export function sourceBoardData(response, step, stepIndex = 0) {
  const page = Number.isInteger(step?.page) ? step.page : null;
  const prefix = page === null ? '' : `From ${response.fileName}, page ${page}: `;
  const text = step?.speech?.startsWith(prefix)
    ? step.speech.slice(prefix.length).trim()
    : String(step?.speech || '').trim();
  const keyTerms = (response.keyTerms || [])
    .filter((item) => page === null || item.page === page)
    .map((item) => item.term)
    .filter((term, index, terms) => typeof term === 'string' && terms.indexOf(term) === index)
    .slice(0, 4);

  return {
    fileName: response.fileName || 'Uploaded PDF',
    page,
    text,
    keyTerms,
    stepIndex,
    stepCount: response.steps?.length || 1,
  };
}
