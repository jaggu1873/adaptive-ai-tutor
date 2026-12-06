import test from 'node:test';
import assert from 'node:assert/strict';
import { mouthShapesForWord, sourceBoardData } from '../src/teacher-presentation.js';

test('mouth cues distinguish visible vowel and consonant shapes', () => {
  assert.deepEqual(mouthShapesForWord('map'), ['closed', 'open', 'closed']);
  assert.deepEqual(mouthShapesForWord('ove'), ['round', 'teeth', 'wide']);
  assert.deepEqual(mouthShapesForWord('mmm'), ['closed']);
  assert.deepEqual(mouthShapesForWord(''), ['open']);
});

test('PDF board model shows the exact cited passage and page-specific terms', () => {
  const response = {
    fileName: 'biology-notes.pdf',
    keyTerms: [
      { term: 'chlorophyll', page: 2 },
      { term: 'light energy', page: 2 },
      { term: 'glucose', page: 5 },
      { term: 'chlorophyll', page: 2 },
    ],
    steps: [
      { page: 2, speech: 'From biology-notes.pdf, page 2: Chlorophyll captures light energy.' },
      { page: 5, speech: 'From biology-notes.pdf, page 5: Plants store chemical energy in glucose.' },
    ],
  };

  assert.deepEqual(sourceBoardData(response, response.steps[0], 0), {
    fileName: 'biology-notes.pdf',
    page: 2,
    text: 'Chlorophyll captures light energy.',
    keyTerms: ['chlorophyll', 'light energy'],
    stepIndex: 0,
    stepCount: 2,
  });
});
