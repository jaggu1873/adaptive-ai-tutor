import './style.css';
import {
  clearStudentSession,
  getStudentSession,
  saveStudentSession,
  validateStudentDetails,
} from './student-session.js';
import { applyTheme, getSavedTheme, toggleTheme } from './theme.js';

let currentTheme = applyTheme(getSavedTheme());

function syncThemeButtons() {
  const label = currentTheme === 'dark' ? 'Light mode' : 'Dark mode';
  const mainLabel = document.querySelector('#theme-toggle-label');
  if (mainLabel) mainLabel.textContent = label;
  const signInBtn = document.querySelector('#signin-theme-toggle .theme-label');
  if (signInBtn) signInBtn.textContent = currentTheme === 'dark' ? 'Light' : 'Dark';
}
syncThemeButtons();

for (const selector of ['#theme-toggle', '#signin-theme-toggle']) {
  document.querySelector(selector)?.addEventListener('click', () => {
    currentTheme = toggleTheme(currentTheme);
    syncThemeButtons();
  });
}

const signInScreen = document.querySelector('#sign-in-screen');
const app = document.querySelector('#app');
const form = document.querySelector('#student-sign-in-form');
const studentIdInput = document.querySelector('#student-id');
const studentNameInput = document.querySelector('#student-name');
const signInMessage = document.querySelector('#sign-in-message');
let tutorModuleLoaded = false;

function setFieldError(input, messageElement, message) {
  input.setAttribute('aria-invalid', String(Boolean(message)));
  messageElement.textContent = message || '';
  messageElement.hidden = !message;
}

function showValidationErrors(errors) {
  setFieldError(studentIdInput, document.querySelector('#student-id-error'), errors.studentId);
  setFieldError(studentNameInput, document.querySelector('#student-name-error'), errors.studentName);
  if (errors.studentId) studentIdInput.focus();
  else if (errors.studentName) studentNameInput.focus();
}

async function openTutor(session) {
  signInScreen.hidden = true;
  app.hidden = false;
  document.querySelector('#welcome-title').textContent = `Welcome, ${session.studentName}`;
  document.querySelector('#student-session-label').textContent = session.studentId;

  if (tutorModuleLoaded) return;
  try {
    await import('./main.js');
    tutorModuleLoaded = true;
  } catch (error) {
    app.hidden = true;
    signInScreen.hidden = false;
    signInMessage.textContent = 'The tutor could not be opened. Please refresh and try again.';
    console.error('Could not open the tutor interface.', error);
  }
}

for (const [input, messageElement] of [
  [studentIdInput, document.querySelector('#student-id-error')],
  [studentNameInput, document.querySelector('#student-name-error')],
]) {
  input.addEventListener('input', () => {
    setFieldError(input, messageElement, '');
    signInMessage.textContent = '';
  });
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  signInMessage.textContent = '';
  const validation = validateStudentDetails(studentIdInput.value, studentNameInput.value);
  showValidationErrors(validation.errors);
  if (!validation.valid) return;

  try {
    const session = saveStudentSession(validation.studentId, validation.studentName);
    await openTutor(session);
  } catch (error) {
    signInMessage.textContent = 'Could not save your session in this browser. Check that local storage is available and try again.';
    console.error('Could not save the student demo session.', error);
  }
});

document.querySelector('#sign-out').addEventListener('click', () => {
  try {
    clearStudentSession();
    window.location.reload();
  } catch (error) {
    document.querySelector('#student-session-message').textContent = 'Could not clear the saved session.';
    console.error('Could not clear the student demo session.', error);
  }
});

const restoredSession = getStudentSession();
if (restoredSession) openTutor(restoredSession);
