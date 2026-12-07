export function createActiveLessonState() {
  let active = null;

  return {
    get current() {
      return active;
    },
    selectGenerated(lesson, response) {
      if (!lesson || !response) throw new TypeError('A generated lesson and response are required.');
      active = { kind: 'generated', lesson, response };
      return active;
    },
    clear() {
      active = null;
    },
  };
}
