// The page's side of the saved phone pictures (PHONE-CORE 2.3, PW-2). The service worker keeps them (sw.js); this
// tells it the phone's limits, what to fetch ahead, which items are decided and when everything must go.

import { readSetting } from "./settings.js";
import { ask } from "./sw-client.js";

const CAP_BYTES = 1_000_000_000; // OD-2: 1 GB (the worker takes half the browser's quota if that is less) ...
const DAYS = 14; // ... and 14 days

const positive = (value, fallback) => (Number.isFinite(value) && value > 0 ? value : fallback);

// To the active worker, which may not control this page yet. Nothing waits for it, and the order is kept.
function tell(message) {
  navigator.serviceWorker?.ready.then(
    (registration) => registration.active?.postMessage(message),
    () => {},
  );
}

// Sent at start, which is also when the worker drops what has outlived its lifetime.
export function sendLimits() {
  tell({
    type: "MEDIA_LIMITS",
    capBytes: positive(readSetting("rg.media.cap", CAP_BYTES), CAP_BYTES),
    days: positive(readSetting("rg.media.days", DAYS), DAYS),
  });
}

// False when no worker controls the page: the caller then fetches ahead in the browser's own way.
export function fetchAhead(urls) {
  const worker = navigator.serviceWorker?.controller;
  worker?.postMessage({ type: "MEDIA_AHEAD", urls });
  return Boolean(worker);
}

const told = new Map(); // path -> decided, as last sent: a refresh of a long list sends only what changed

// [[item's media path, decided]]: when the cache is full, the decided go first.
export function markDecided(marks) {
  const changed = marks.filter(([path, decided]) => told.get(path) !== decided);
  if (!changed.length) return;
  for (const [path, decided] of changed) told.set(path, decided);
  const those = (wanted) => changed.filter(([, decided]) => decided === wanted).map(([path]) => path);
  tell({ type: "MEDIA_DECIDED", decided: those(true), undecided: those(false) });
}

// The gateway no longer knows this phone (4.3). The worker wipes; the page deletes the cache too, in case no worker
// is there to be told.
export async function wipeMedia() {
  told.clear();
  tell({ type: "MEDIA_WIPE" });
  const names = (await window.caches?.keys()) || [];
  await Promise.all(names.filter((name) => name.startsWith("rg-media-")).map((name) => caches.delete(name)));
}

// PHONE-UX-19B: the owner clears them. The worker answers once they are gone, so what is counted next is what is left.
export async function clearMedia() {
  const worker = navigator.serviceWorker?.controller;
  if (worker) await ask(worker, { type: "MEDIA_WIPE" });
  await wipeMedia();
  return mediaStats();
}

// {count, bytes, capBytes, days}, or null when there is no worker to ask.
export function mediaStats() {
  const worker = navigator.serviceWorker?.controller;
  return worker ? ask(worker, { type: "MEDIA_STATS" }) : Promise.resolve(null);
}
