import { TalkingHead } from '@met4citizen/talkinghead';

export class TalkingHeadTeacher {
  constructor({ scene, camera, container, modelUrl, body = 'M' }) {
    if (!scene || !camera) throw new Error('TalkingHead requires an existing Three.js scene and camera.');

    this.scene = scene;
    this.camera = camera;
    this.container = container;
    this.modelUrl = modelUrl;
    this.body = body;
    this.head = null;
    this.loaded = false;
  }

  async load(onProgress = null) {
    if (this.loaded) return;

    this.head = new TalkingHead(this.container, {
      avatarOnly: true,
      avatarOnlyScene: this.scene,
      avatarOnlyCamera: this.camera,
      lipsyncModules: [],
      lipsyncLang: 'en',
      modelRoot: 'Armature',
      modelPixelRatio: 1,
      modelFPS: 30,
      avatarMute: true,
      avatarMood: 'neutral',
      avatarIdleEyeContact: 0.55,
      avatarIdleHeadMove: 0.35,
      avatarSpeakingEyeContact: 0.8,
      avatarSpeakingHeadMove: 0.45,
    });

    await this.head.showAvatar({
      url: this.modelUrl,
      body: this.body,
      avatarMood: 'neutral',
      lipsyncLang: 'en',
      retarget: {
        origin: { x: -3.15, y: 0, z: 0.28 },
        scaleToHipsLevel: 2.35,
      },
    }, onProgress);

    this.loaded = true;
    this.head.start();
  }

  animate(deltaSeconds) {
    if (this.loaded && this.head) this.head.animate(deltaSeconds * 1000);
  }

  beginSpeaking() {
    if (!this.loaded) return;
    this.head.lookAtCamera(500);
    this.head.makeEyeContact(700);
  }

  endSpeaking() {
    if (!this.loaded) return;
    this.head.stopGesture(300);
  }

  pause() {
    if (!this.loaded) return;
  }

  resume() {
    if (!this.loaded) return;
    this.head.lookAtCamera(300);
  }

  playPointingGesture() {
    if (!this.loaded) return;
    this.head.lookAt(0.72, 0.42, 700);
    this.head.playGesture('index', 1.8, true, 350);
  }

  lookAtBoard(duration = 700) {
    if (!this.loaded) return;
    this.head.lookAt(0.72, 0.42, duration);
  }

  lookAtLearner(duration = 700) {
    if (!this.loaded) return;
    this.head.lookAtCamera(duration);
    this.head.makeEyeContact(duration);
  }

  dispose() {
    if (!this.head) return;
    this.head.dispose();
    this.head = null;
    this.loaded = false;
  }
}
