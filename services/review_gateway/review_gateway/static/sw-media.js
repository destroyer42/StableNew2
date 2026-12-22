// The service worker's saved pictures (PHONE-CORE 2.3, PW-2). This is not a script of its own: the server adds it to
// the end of sw.js, so there is one worker, one file at /sw.js and one version. Here for sw.js's 300-line cap.
//
// A rendition's address names its original's SHA-256, so it never changes meaning: the saved copy answers first. The
// IndexedDB store "media" has a row for each ({url, bytes, stored_at, used_at, ahead}); a copy with no row is never
// given out. "meta" holds the phone's limits and which items are decided. A row with `pin` belongs to a downloaded run
// (sw-downloads.js): it does not count for the cap, does not age, and goes only with its download or on a 401.

const MEDIA = "rg-media-1";
const PICTURE = /^\/media\/[^/]+\/[0-9a-f]{64}\/(thumb|preview)$/;
const ITEM = /^\/media\/[^/]+\/[0-9a-f]{64}$/;
const DAY_MS = 86400000;
const DEFAULTS = { capBytes: 1_000_000_000, days: 14 }; // OD-2

let database = null;
let generation = 0; // a wipe moves it on, so what was asked for before it is not saved after it
const loading = new Map(); // address -> {ahead, answer: the answer on its way}
let queue = Promise.resolve(); // changes to what is saved, one at a time

function inOrder(task) {
  queue = queue.then(task).catch((error) => console.warn("saved pictures", error));
  return queue;
}

function opened() {
  database ||= new Promise((resolve, reject) => {
    const request = indexedDB.open("rg", 1); // PO-1 adds its stores with the next version
    request.onupgradeneeded = () => {
      request.result.createObjectStore("media", { keyPath: "url" });
      request.result.createObjectStore("meta", { keyPath: "name" });
    };
    request.onsuccess = () => {
      request.result.onversionchange = () => {
        request.result.close();
        database = null;
      };
      resolve(request.result);
    };
    request.onerror = () => {
      database = null;
      reject(request.error);
    };
  });
  return database;
}

// One transaction on one store; what the request that `act` returns read.
async function stored(name, mode, act) {
  const db = await opened();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(name, mode);
    const request = act(transaction.objectStore(name));
    transaction.oncomplete = () => resolve(request?.result);
    transaction.onabort = () => reject(transaction.error);
  });
}

const rows = () => stored("media", "readonly", (store) => store.getAll());
const looseRows = async () => (await rows()).filter((row) => !row.pin);
const itemPath = (url) => url.slice(0, url.lastIndexOf("/"));
const decidedMarks = () => IDBKeyRange.bound("decided:", "decided:\uffff");
const total = (found) => found.reduce((sum, row) => sum + row.bytes, 0);
const limits = async () => (await stored("meta", "readonly", (store) => store.get("limits"))) || DEFAULTS;
const expired = (row, days) => !row.pin && row.stored_at < Date.now() - days * DAY_MS;

// The setting, or half of what the browser will give this origin if that is less.
async function cap(capBytes) {
  const quota = (await navigator.storage?.estimate?.().catch(() => null))?.quota;
  return quota === undefined ? capBytes : Math.min(capBytes, Math.floor(quota / 2));
}

async function drop(url) {
  await (await caches.open(MEDIA)).delete(url);
  await stored("media", "readwrite", (store) => store.delete(url));
}

// Down to `target` bytes: the pictures of decided items go first, then the longest unused.
async function shrink(found, target) {
  const marks = await stored("meta", "readonly", (store) => store.getAll(decidedMarks()));
  const decided = new Set(marks.map((mark) => mark.name.slice("decided:".length)));
  const rank = (row) => (decided.has(itemPath(row.url)) ? 0 : 1);
  let size = total(found);
  for (const row of found.sort((a, b) => rank(a) - rank(b) || a.used_at - b.used_at)) {
    if (size <= target) return;
    await drop(row.url);
    size -= row.bytes;
  }
}

// What has outlived its lifetime goes first. Then, only when over the cap, enough to be under 90 % of it.
async function evict() {
  const { capBytes, days } = await limits();
  const kept = [];
  for (const row of await looseRows()) {
    if (expired(row, days)) await drop(row.url);
    else kept.push(row);
  }
  const limit = await cap(capBytes);
  if (total(kept) > limit) await shrink(kept, 0.9 * limit);
}

// At activation and when the app is opened: copies and rows that lost their other half, old marks, then eviction.
async function tidy() {
  const cache = (await caches.has(MEDIA)) ? await caches.open(MEDIA) : null;
  const copies = new Set(((await cache?.keys()) || []).map((request) => new URL(request.url).pathname));
  const indexed = new Set(await stored("media", "readonly", (store) => store.getAllKeys()));
  for (const url of copies) if (!indexed.has(url)) await cache.delete(url);
  const lost = [...indexed].filter((url) => !copies.has(url));
  await stored("media", "readwrite", (store) => lost.forEach((url) => store.delete(url)));
  const oldest = Date.now() - (await limits()).days * DAY_MS;
  const marks = await stored("meta", "readonly", (store) => store.getAll(decidedMarks()));
  // A downloaded run needs its marks for as long as it is here: they say what was already decided.
  const pinned = new Set((await rows()).filter((row) => row.pin).map((row) => `decided:${itemPath(row.url)}`));
  const old = marks.filter((mark) => mark.at < oldest && !pinned.has(mark.name)).map((mark) => mark.name);
  await stored("meta", "readwrite", (store) => old.forEach((name) => store.delete(name)));
  await evict();
}

// The only place a rendition is stored. An original never is (S6), whoever asks.
async function putPicture(url, response) {
  const wanted = PICTURE.test(url) || (pinning.has(url) && CLIP.test(url)); // a clip only for a download
  if (url.endsWith("/original") || !wanted) throw new Error(`never stored: ${url}`);
  await (await caches.open(MEDIA)).put(url, response);
}

async function keep(url, headers, blob, ahead, asked) {
  const before = await stored("media", "readonly", (store) => store.get(url));
  const pin = pinning.has(url) || Boolean(before?.pin);
  if (asked !== generation || (!pin && blob.size > (await cap((await limits()).capBytes)))) return;
  const put = () => putPicture(url, new Response(blob, { headers }));
  await put().catch(async (error) => {
    if (error.name !== "QuotaExceededError") throw error;
    const found = await looseRows(); // the browser has less room than it said: make some, and try once more
    await shrink(found, 0.9 * total(found));
    await put();
  });
  const now = Date.now();
  const row = { url, bytes: blob.size, stored_at: now, used_at: now, ahead, pin };
  await stored("media", "readwrite", (store) => store.put(row));
  await evict();
}

// The saved copy of a picture that is within its lifetime, or null (also when the index cannot be read).
async function fresh(url) {
  try {
    const row = await stored("media", "readonly", (store) => store.get(url));
    if (!row || expired(row, (await limits()).days)) return null;
    const copy = await caches.match(url, { cacheName: MEDIA });
    return copy ? { copy, ahead: row.ahead } : null;
  } catch {
    return null;
  }
}

// A view used the saved copy: it is now the most recently used, and no longer merely fetched ahead.
function used(url) {
  return inOrder(() =>
    stored("media", "readwrite", (store) => {
      const request = store.get(url);
      request.onsuccess = () => request.result && store.put({ ...request.result, used_at: Date.now(), ahead: false });
    }),
  );
}

// One request for one picture at a time, past the browser's HTTP cache, so that this cache holds the only copy and a
// wipe leaves none. Saved only when it is this gateway's own successful, direct image (for a download, also a clip).
function load(url, ahead) {
  if (loading.has(url)) return loading.get(url).answer;
  const asked = generation;
  const answer = (async () => {
    const response = await fetch(url, { cache: "no-store", credentials: "same-origin", redirect: "error" });
    if (response.status === 401) await wipe();
    const blob = await response.blob();
    const right = (response.headers.get("Content-Type") || "").startsWith(CLIP.test(url) ? "video/" : "image/");
    const kept =
      response.status === 200 && response.type === "basic" && right
        ? inOrder(() => keep(url, response.headers, blob, ahead, asked))
        : null;
    return { response, blob, kept };
  })();
  const entry = { ahead, answer };
  // Only once it is saved (its row is what `fresh` reads) is it no longer on its way: a view in between would find
  // neither and ask again, and be told "network" for a picture that was fetched ahead.
  const settled = () => loading.get(url) === entry && loading.delete(url);
  loading.set(url, entry);
  answer.then(({ kept }) => Promise.resolve(kept).then(settled), settled);
  return answer;
}

// Resource timing shows no bytes for any answer through a worker, so the worker says where the picture came from, in
// a header the page can read (features/timing).
function labelled(body, from, source) {
  const headers = new Headers(from.headers);
  headers.set("Server-Timing", `rg-source;desc="${source}"`);
  return new Response(body, { status: from.status, statusText: from.statusText, headers });
}

// A view's own request: the saved copy, else the answer already on its way, else a new request.
async function view(url) {
  const saved = await fresh(url);
  if (saved) return labelled(saved.copy.body, saved.copy, saved.ahead ? "prefetch" : "cache");
  const pending = loading.get(url);
  const joined = await pending?.answer.catch(() => null);
  const { response, blob } = joined || (await load(url, false));
  return labelled(blob, response, joined && pending.ahead ? "prefetch" : "network");
}

// PHONE-FAST's next pictures. One already saved, or on its way, is not asked for again.
async function fetchAhead(urls) {
  const wanted = urls.filter((url) => PICTURE.test(url));
  await Promise.allSettled(wanted.map(async (url) => (await fresh(url)) || load(url, true)));
  await queue;
}

function mark(decided, undecided) {
  const at = Date.now();
  return inOrder(() =>
    stored("meta", "readwrite", (store) => {
      for (const item of decided) if (ITEM.test(item)) store.put({ name: `decided:${item}`, at });
      for (const item of undecided) store.delete(`decided:${item}`);
    }),
  );
}

// A 401 (4.3): every saved picture, the downloaded runs and what is known about them go. The phone's limits stay.
function wipe() {
  generation += 1;
  loading.clear();
  return inOrder(async () => {
    const names = (await caches.keys()).filter((name) => name.startsWith("rg-media-"));
    await Promise.all(names.map((name) => caches.delete(name)));
    await stored("media", "readwrite", (store) => store.clear());
    await stored("meta", "readwrite", (store) => store.delete(decidedMarks()));
    await stored("meta", "readwrite", (store) => store.delete(downloadRecords()));
  });
}

function setLimits({ capBytes, days }) {
  return inOrder(async () => {
    await stored("meta", "readwrite", (store) => store.put({ name: "limits", capBytes, days }));
    await tidy();
  });
}

async function stats() {
  const { capBytes, days } = await limits();
  const found = await looseRows(); // the downloads are listed by themselves
  return { count: found.length, bytes: total(found), capBytes: await cap(capBytes), days };
}

// A later cache's name replaces this one's; then what has outlived its lifetime goes.
async function takeOverMedia() {
  const old = (await caches.keys()).filter((name) => name.startsWith("rg-media-") && name !== MEDIA);
  await Promise.all(old.map((name) => caches.delete(name)));
  await inOrder(tidy);
}

// The address of a phone rendition a picture on the page asks for, or null. Opening one by itself is not that.
function picturePath(request) {
  if (request.method !== "GET" || request.destination !== "image" || request.headers.has("range")) return null;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || url.search) return null;
  return PICTURE.test(url.pathname) ? url.pathname : null;
}

self.addEventListener("activate", (event) => event.waitUntil(takeOverMedia()));

self.addEventListener("fetch", (event) => {
  const picture = picturePath(event.request);
  if (!picture) return;
  const answered = view(picture);
  event.respondWith(answered);
  event.waitUntil(answered.then(() => used(picture)).catch(() => {}));
});

const MEDIA_MESSAGES = {
  MEDIA_LIMITS: (data) => setLimits(data),
  MEDIA_AHEAD: (data) => fetchAhead(data.urls),
  MEDIA_DECIDED: (data) => mark(data.decided, data.undecided),
  MEDIA_WIPE: () => wipe(),
  MEDIA_STATS: () => stats(),
};

// Only this origin's own pages can send these.
self.addEventListener("message", (event) => {
  const act = MEDIA_MESSAGES[event.data?.type];
  if (act) event.waitUntil(Promise.resolve(act(event.data)).then((value) => event.ports[0]?.postMessage(value)));
});
