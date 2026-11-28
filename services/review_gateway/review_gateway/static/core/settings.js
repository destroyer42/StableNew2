// Settings kept on this phone.

// Per-phone settings; a phone without storage just keeps the default.
export function readSetting(name, fallback) {
  try {
    return JSON.parse(localStorage.getItem(name)) ?? fallback;
  } catch {
    return fallback;
  }
}

// Everything kept under names that start with ``prefix``.
export function forgetSettings(prefix) {
  try {
    for (const name of Object.keys(localStorage).filter((name) => name.startsWith(prefix))) localStorage.removeItem(name);
  } catch {
    /* private browsing: nothing was kept */
  }
}

export function writeSetting(name, value) {
  try {
    localStorage.setItem(name, JSON.stringify(value));
  } catch {
    /* private browsing */
  }
}
