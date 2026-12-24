// What this phone may do: the session's grants, read once.

import { api } from "./api.js";
import { bus } from "./bus.js";

let scopes = null; // the session's grants, read once

// A new pairing has its own grants.
export const forgetScopes = () => {
  scopes = null;
  reading = null;
};

// Screens ask at once, all of them: they share the one read that is on its way.
let reading = null;

// PHONE-CREATE-REDRAW: told once, here, when what canQueue() answers changes. A read that fails holds nothing and tells
// nobody.
function hold(list) {
  const before = canQueue();
  scopes = list;
  if (canQueue() !== before) bus.emit("session:grants");
  return scopes;
}

// PHONE-UX-21B: the grants the start-up call (or the last one, saved) named.
export const setScopes = (list) => {
  hold(Array.isArray(list) ? list : null);
};
export const heldScopes = () => scopes;

export async function loadScopes() {
  if (scopes !== null) return scopes;
  reading ??= api("/api/session")
    .then((session) => hold(session.scopes || []))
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
