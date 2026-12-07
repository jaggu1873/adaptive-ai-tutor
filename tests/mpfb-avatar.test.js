import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';

function readGlbJson(filePath) {
  const bytes = readFileSync(filePath);
  assert.equal(bytes.subarray(0, 4).toString('ascii'), 'glTF');
  const jsonLength = bytes.readUInt32LE(12);
  return JSON.parse(bytes.subarray(20, 20 + jsonLength).toString('utf8').trim());
}

test('staged MPFB avatar remains separate and contains the required TalkingHead rig', () => {
  const legacyPath = 'public/models/model.glb';
  const mpfbPath = 'public/models/mpfb-talkinghead.glb';
  assert.equal(existsSync(legacyPath), true);
  assert.equal(existsSync(mpfbPath), true);

  const glb = readGlbJson(mpfbPath);
  const nodeNames = new Set(glb.nodes.map(node => node.name).filter(Boolean));
  const targetNames = new Set();
  for (const mesh of glb.meshes || []) {
    for (const name of mesh.extras?.targetNames || []) targetNames.add(name);
  }

  assert.equal(nodeNames.has('Armature'), true);
  for (const bone of ['Hips', 'Spine', 'Neck', 'Head', 'LeftArm', 'RightArm', 'LeftForeArm', 'RightForeArm']) {
    assert.equal(nodeNames.has(bone), true, `missing required bone: ${bone}`);
  }
  for (const target of ['jawOpen', 'eyeBlinkLeft', 'eyeBlinkRight', 'mouthSmileLeft', 'mouthFrownLeft']) {
    assert.equal(targetNames.has(target), true, `missing ARKit target: ${target}`);
  }
  for (const viseme of ['viseme_PP', 'viseme_FF', 'viseme_aa', 'viseme_E', 'viseme_I', 'viseme_O', 'viseme_U']) {
    assert.equal(targetNames.has(viseme), true, `missing Oculus viseme: ${viseme}`);
  }
  assert.equal((glb.animations || []).length, 0);
});
