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
  clips.clear();
  tell({ type: "MEDIA_WIPE" });
  const names = (await window.caches?.keys()) || [];
  await Promise.all(names.filter((name) => name.startsWith("rg-media-")).map((name) => caches.delete(name)));
}

// PHONE-UX-19B: the owner clears them. The worker answers once they are gone, so what is counted next is what is left.
// Downloaded runs are not cached pictures: they stay, and so do the marks of what is decided (PHONE-UX-24).
export async function clearMedia() {
  await toWorker({ type: "MEDIA_CLEAR" }, WORKER_MS);
  return mediaStats();
}

// {count, bytes, capBytes, days}, or null when there is no worker to ask.
export function mediaStats() {
  return toWorker({ type: "MEDIA_STATS" });
}

// --- downloaded runs (PHONE-UX-24; core/downloads.js) ----------------------------------------------------------------

export const WORKER_MS = 20000; // changes to what is saved wait for one another in the worker

// The answer of the worker that controls this page, or null: there is none, or it did not answer in time.
export function toWorker(message, limit) {
  const worker = navigator.serviceWorker?.controller;
  return worker ? ask(worker, message, limit) : Promise.resolve(null);
}

const clips = new Set(); // addresses of the downloaded clips
const isClip = (url) => url.endsWith("/video");

export function setSavedClips(urls) {
  clips.clear();
  for (const url of urls.filter(isClip)) clips.add(url);
}

// A downloaded clip is asked for in the form the worker answers; every other clip comes from the gateway.
export const clipAddress = (url) => (clips.has(url) ? `${url}?saved` : url);

// {id, title, entries: [{item, files}], skipped, saved, decided: item paths decided on this phone}, or null.
export const readDownload = (id) => toWorker({ type: "DOWNLOAD_READ", id }, WORKER_MS);

// The entries of a downloaded run that can be shown with no signal, all their files being saved, or null.
export async function storedRun(id) {
  const record = await readDownload(id);
  const saved = new Set(record?.saved);
  const entries = (record?.entries || []).filter((entry) => entry.files.every((url) => saved.has(url)));
  if (!entries.length) return null;
  for (const url of [...saved].filter(isClip)) clips.add(url); // the screen may come before the first list of downloads
  return { title: record.title, items: entries.map((entry) => entry.item), decided: new Set(record.decided) };
}
