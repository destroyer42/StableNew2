// What this phone may do: the session's grants, read once.

import { api } from "./api.js";
import { bus } from "./bus.js";
import { startOver } from "./prime.js";

let scopes = null; // the session's grants, read once
let session = null; // the gateway's whole answer, from the start-up call or this page's own read
let heldAt = 0;

// A new pairing has its own grants.
export const forgetScopes = () => {
  scopes = null;
  session = null;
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

// PHONE-UX-21C: the session as the gateway gave it: one read an open, shared by everybody who asks. ``maxAgeMs`` is for
// what the PC may have changed since. live.js asks the gateway itself, to hear that this phone is no longer paired.
export const holdSession = (found) => {
  session = found;
  heldAt = Date.now();
  hold(found.scopes || []);
  return found;
};

export async function readSession(maxAgeMs = Infinity) {
  await startOver();
  if (session && Date.now() - heldAt <= maxAgeMs) return session;
  reading ??= api("/api/session")
    .then(holdSession)
    .finally(() => {
      reading = null;
    });
  return reading;
}

export async function loadScopes() {
  if (scopes !== null) return scopes;
  return readSession().then(
    (found) => found.scopes || [],
    () => [],
  );
}

export const canQueue = () => Array.isArray(scopes) && scopes.includes("queue");

export const canUpdate = () => Array.isArray(scopes) && scopes.includes("admin");

// Scopes are loaded and lack "admin": the phone is known not to hold the update grant (not loaded yet is "unknown").
export const lacksUpdateGrant = () => Array.isArray(scopes) && !scopes.includes("admin");
