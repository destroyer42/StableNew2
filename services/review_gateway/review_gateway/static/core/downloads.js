// PHONE-UX-24: runs downloaded to review with no signal: what one needs, saving it a file at a time, going on after a
// break, and letting it go once its run is decided and sent. The service worker holds the files and the item lists
// (sw-downloads.js); the decisions go through the send list as always. How far a download is, is always counted from the
// files the worker says it has: a half-finished one can never say "Downloaded".

import { bus } from "./bus.js";
import { membersOf } from "./groups.js";
import { mediaPath, mediaUrl } from "./media.js";
import { WORKER_MS, readDownload, setSavedClips, toWorker } from "./media-cache.js";
import { QUEUE_KEY, isRequest, readList } from "./outbox.js";
import { readPages } from "./pages.js";
import { key, needsReview, noteDecided } from "./store.js";
import { persist } from "./sw-client.js";

const AT_ONCE = 3; // files saved at a time: the screen being looked at must still get its pictures
const FILE_MS = 180000; // a clip over a poor link
const SIZED = 40; // files of one kind asked for their size; the rest are taken to be alike. Clips are all asked
const SETTLE_MS = 1500; // the last answers of the send list, before the run is read again

let list = []; // the worker's downloads, newest first: {id, title, count, files, saved, bytes, skipped}
const running = new Map(); // run -> {stopped}: being saved now
const checking = new Set(); // runs whose size is being worked out
const trouble = new Map(); // run -> "offline" or "room": why the last attempt stopped

export const downloads = () => list;
export const canDownload = () => Boolean(navigator.serviceWorker?.controller);
const changed = () => bus.emit("downloads:changed");
const find = (id) => list.find((download) => download.id === id);

// {state: "none" | "checking" | "saving" | "stopped" | "done", download, why}
export function stateOf(id) {
  const download = find(id);
  if (!download) return { state: checking.has(id) ? "checking" : "none" };
  if (running.has(id)) return { state: "saving", download };
  const saved = new Set(download.saved);
  const whole = download.files.length > 0 && download.files.every((url) => saved.has(url));
  return { state: whole ? "done" : "stopped", download, why: trouble.get(id) };
}

async function reread() {
  const found = await toWorker({ type: "DOWNLOAD_LIST" }, WORKER_MS);
  if (found) list = found;
  setSavedClips(list.flatMap((download) => download.saved));
  changed();
}

// The files one entry needs, for every member of a stage group; null when one has no phone-sized version. An original
// is never saved.
function filesFor(entry) {
  const files = [];
  for (const item of membersOf(entry)) {
    const large = item.kind === "video" ? "video" : "preview";
    if (!item.variants.includes(large)) return null;
    if (item.variants.includes("thumb")) files.push(mediaUrl(item, "thumb"));
    files.push(mediaUrl(item, large));
  }
  return files;
}

// {entries: [{item, files}], skipped: {clips, pictures}}
function entriesOf(items) {
  const entries = items.map((item) => ({ item, files: filesFor(item) }));
  const out = entries.filter((entry) => !entry.files);
  const clips = out.filter(({ item }) => item.kind === "video").length;
  return { entries: entries.filter((entry) => entry.files), skipped: { clips, pictures: out.length - clips } };
}

const readWhole = async (id) =>
  (await readPages(`/api/runs/${encodeURIComponent(id)}`, { groups: "1" }, "items", Infinity)).items;

async function inParallel(things, most, work) {
  const left = [...things];
  const next = async () => {
    while (left.length) await work(left.shift());
  };
  await Promise.all(Array.from({ length: most }, next));
}

async function sizeOf(files) {
  let bytes = 0;
  for (const kind of ["thumb", "preview", "video"]) {
    const alike = files.filter((url) => url.endsWith(`/${kind}`));
    const asked = kind === "video" ? alike : alike.slice(0, SIZED);
    let sum = 0;
    await inParallel(asked, 2 * AT_ONCE, async (url) => {
      const answer = await fetch(url, { method: "HEAD", credentials: "same-origin", cache: "no-store" });
      if (answer.ok) sum += Number(answer.headers.get("Content-Length")) || 0;
    });
    if (asked.length) bytes += (sum / asked.length) * alike.length;
  }
  return bytes;
}

// What a download of this run would be: {entries, skipped, bytes, short}. ``short``: the browser has less room than that.
export async function planOf(id) {
  checking.add(id);
  changed();
  try {
    const items = await readWhole(id);
    noteDecided(items.flatMap(membersOf)); // the phone's own marks now say what the gateway says
    const plan = entriesOf(items);
    const bytes = await sizeOf(plan.entries.flatMap((entry) => entry.files));
    const room = await navigator.storage?.estimate?.().catch(() => null);
    return { ...plan, bytes, short: room?.quota !== undefined && room.quota - room.usage < bytes };
  } finally {
    checking.delete(id);
    changed();
  }
}

export async function startDownload(id, title, { entries, skipped }) {
  if (!(await toWorker({ type: "DOWNLOAD_PUT", id, title, entries, skipped }, WORKER_MS))) return false;
  persist().catch(() => false); // asked again: this is what it is for
  await reread();
  resume(id);
  return true;
}

// A file the gateway no longer has: its entry is left out, and counted as such.
async function leaveOut(id, missing) {
  const record = await readDownload(id);
  if (!record) return null;
  const entries = record.entries.filter((entry) => !entry.files.some((url) => missing.has(url)));
  if (!entries.length) return toWorker({ type: "DOWNLOAD_DROP", id }, WORKER_MS);
  const pictures = record.skipped.pictures + record.entries.length - entries.length;
  return toWorker({ type: "DOWNLOAD_ITEMS", id, entries, skipped: { ...record.skipped, pictures } }, WORKER_MS);
}

// Saves what is not saved yet, until all of it is or something stops it. Never runs twice for one run.
export async function resume(id) {
  const download = find(id);
  if (!download || running.has(id)) return;
  const job = { stopped: false };
  running.set(id, job);
  trouble.delete(id);
  changed();
  const missing = new Set();
  const have = new Set(download.saved);
  try {
    await inParallel(download.files.filter((url) => !have.has(url)), AT_ONCE, async (url) => {
      if (job.stopped) return;
      const answer = await toWorker({ type: "DOWNLOAD_SAVE", id, url }, FILE_MS);
      if (answer?.saved) {
        const now = find(id);
        if (now && !now.saved.includes(url)) now.saved.push(url);
        return changed();
      }
      if (answer?.status === 404) return missing.add(url);
      if (!job.stopped) trouble.set(id, answer?.status === 200 ? "room" : "offline");
      job.stopped = true;
    });
    if (missing.size) await leaveOut(id, missing);
  } finally {
    if (running.get(id) === job) running.delete(id);
    await reread();
  }
}

export async function removeDownload(id) {
  const job = running.get(id);
  if (job) job.stopped = true;
  running.delete(id); // downloaded again, it starts afresh and does not wait for a file still on its way
  trouble.delete(id);
  await toWorker({ type: "DOWNLOAD_DROP", id }, WORKER_MS);
  await reread();
}

// Reads the run again: a download none of whose items waits, with nothing of it unsent, is let go; else its item list is
// brought up to date. Without an answer it stays as it is.
async function settle(id) {
  const record = await readDownload(id);
  if (!record) return;
  const mine = new Set(record.entries.flatMap(({ item }) => membersOf(item)).map(key));
  const unsent = () => readList(QUEUE_KEY).some((entry) => !isRequest(entry) && mine.has(key(entry)));
  if (unsent()) return;
  const fresh = (await readWhole(id)).filter((item) => membersOf(item).some((member) => mine.has(key(member))));
  if (unsent()) return; // decided while the run was read
  noteDecided(fresh.flatMap(membersOf)); // one the PC refused since is to review again
  if (!fresh.some(needsReview)) return removeDownload(id);
  await toWorker({ type: "DOWNLOAD_ITEMS", id, entries: entriesOf(fresh).entries }, WORKER_MS);
}

const settleAll = async (wanted) => {
  for (const { id } of wanted) await settle(id).catch((error) => console.warn("a downloaded run", error));
};

// Everything on this phone, brought up to date and gone on with: at start and when the signal is back.
async function goOn() {
  await settleAll([...list]);
  await reread();
  for (const { id } of list) if (stateOf(id).state === "stopped") await resume(id);
}

// The send list ran empty: the runs this phone has decided to the end may go.
async function afterSending() {
  const decided = [];
  for (const download of list) {
    const record = await readDownload(download.id);
    const marks = new Set(record?.decided);
    const members = record?.entries.flatMap(({ item }) => membersOf(item)) || [];
    if (members.every((item) => !needsReview(item) || marks.has(mediaPath(item)))) decided.push(download);
  }
  await settleAll(decided);
}

let settling = 0;
let known = Promise.resolve();
export const whenKnown = () => known; // the worker has said once what is downloaded

export function openDownloads() {
  known = reread();
  const go = () => goOn().catch((error) => console.warn("downloaded runs", error));
  known.then(go);
  window.addEventListener("online", go);
  // Not every break is one the browser notices: what no answer stopped is tried again with the app's own refresh.
  bus.on("app:refresh", () => list.forEach(({ id }) => trouble.get(id) === "offline" && resume(id)));
  bus.on("unsent:changed", () => {
    clearTimeout(settling);
    if (!list.length || readList(QUEUE_KEY).length) return;
    settling = setTimeout(() => afterSending().catch((error) => console.warn("downloaded runs", error)), SETTLE_MS);
  });
  bus.on("session:lost", () => reread()); // a 401 took them too
}
