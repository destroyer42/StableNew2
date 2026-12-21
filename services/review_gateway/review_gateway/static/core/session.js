// What this phone may do: the session's grants, read once.

import { api } from "./api.js";

let scopes = null; // the session's grants, read once

// A new pairing has its own grants.
export const forgetScopes = () => {
  scopes = null;
  reading = null;
};

// Screens ask at once, all of them: they share the one read that is on its way.
let reading = null;

// PHONE-UX-21B: the grants the start-up call (or the last one, saved) named.
export const setScopes = (list) => {
  scopes = Array.isArray(list) ? list : null;
};
export const heldScopes = () => scopes;

export async function loadScopes() {
  if (scopes !== null) return scopes;
  reading ??= api("/api/session")
    .then((session) => (scopes = session.scopes || []))
    .catch(() => [])
    .finally(() => {
      reading = null;
    });
  return reading;
}

export const canQueue = () => Array.isArray(scopes) && scopes.includes("queue");

export const canUpdate = () => Array.isArray(scopes) && scopes.includes("admin");

// Scopes are loaded and lack "admin": the phone is known not to hold the update grant (not loaded yet is "unknown").
export const lacksUpdateGrant = () => Array.isArray(scopes) && !scopes.includes("admin");
