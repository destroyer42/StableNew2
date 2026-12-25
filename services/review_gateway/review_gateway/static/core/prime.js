// PHONE-UX-21B: answers the one start-up call (core/start.js) already holds, handed to the reads that would ask again.
// A read takes its answer once; one the start call is still to bring waits for it. Nothing here is a cache: an answer
// is used once and not for longer than FRESH_MS.

const FRESH_MS = 20000;
const primed = new Map(); // address -> {body, at}
let starting = null; // the start-up call while it is on its way

// The reads the start call answers for: only these wait for it.
const answered = (key) =>
  key === "/api/status" ||
  key === "/api/catalog" ||
  key.startsWith("/api/catalog/") ||
  key.startsWith("/api/sections?");

export const prime = (key, body) => primed.set(key, { body, at: Date.now() });
export const beginStart = (promise) => {
  starting = promise.finally(() => {
    starting = null;
  });
  return starting;
};

// Resolves when the start-up call is over, however it ended; at once when none is on its way.
export const startOver = () => Promise.resolve(starting).catch(() => {});

// The answer held for ``key``, or undefined. Waits for the start-up call when it is on its way and answers for this.
export async function take(key) {
  if (!primed.has(key) && starting && answered(key)) await starting.catch(() => {});
  const found = primed.get(key);
  primed.delete(key);
  return found && Date.now() - found.at < FRESH_MS ? found.body : undefined;
}
