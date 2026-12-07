export const THEME_STORAGE_KEY = 'adaptiveTutorTheme';

export function getSavedTheme(storage = globalThis.localStorage) {
  try {
    const value = storage?.getItem?.(THEME_STORAGE_KEY);
    return value === 'dark' ? 'dark' : 'light';
  } catch {
    return 'light';
  }
}

export function applyTheme(theme, root = globalThis.document?.documentElement) {
  const normalized = theme === 'dark' ? 'dark' : 'light';
  if (root) {
    root.dataset.theme = normalized;
    const meta = globalThis.document?.querySelector?.('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute('content', normalized === 'dark' ? '#0b1220' : '#f4f7fb');
    }
  }
  return normalized;
}

export function saveTheme(theme, storage = globalThis.localStorage) {
  const normalized = theme === 'dark' ? 'dark' : 'light';
  try {
    storage?.setItem?.(THEME_STORAGE_KEY, normalized);
  } catch {
    // Storage may be unavailable in restricted contexts.
  }
  return normalized;
}

export function toggleTheme(currentTheme, storage = globalThis.localStorage) {
  const next = currentTheme === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  saveTheme(next, storage);
  return next;
}
