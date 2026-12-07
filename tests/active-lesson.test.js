import test from 'node:test';
import assert from 'node:assert/strict';
import { createActiveLessonState } from '../src/active-lesson.js';

test('the classroom starts empty until a source-grounded lesson is generated', () => {
  const state = createActiveLessonState();
  assert.equal(state.current, null);
});

test('a generated lesson becomes the only active classroom lesson', () => {
  const state = createActiveLessonState();
  const generated = { title: 'Source lesson' };
  const response = { content: { key_idea: 'A source-backed explanation.' } };
  assert.deepEqual(state.selectGenerated(generated, response), { kind: 'generated', lesson: generated, response });
  assert.equal(state.current.lesson, generated);
  assert.equal(state.current.kind, 'generated');
});

test('clearing a lesson leaves no curriculum lesson to overwrite it', () => {
  const state = createActiveLessonState();
  state.selectGenerated({ title: 'Source lesson' }, { content: {} });
  state.clear();
  assert.equal(state.current, null);
});
