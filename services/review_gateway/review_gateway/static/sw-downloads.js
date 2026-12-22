// PHONE-UX-24: runs the owner downloaded, to review with no signal. Like sw-media.js it is added to the end of sw.js.
//
// A download is a record in "meta" ({name: "download:<run>", id, title, at, entries: [{item, files}], files, skipped})
// and its files are ordinary rows and copies of sw-media.js, pinned: neither the cap, nor age, nor "Clear cached
// pictures" takes them. What is downloaded is always counted from the files really saved; nothing here says "done".

const CLIP = /^\/media\/[^/]+\/[0-9a-f]{64}\/video$/;
const DOWNLOAD = "download:";
const pinning = new Set(); // addresses being saved for a download now: `keep` pins what it writes for them

const savable = (url) => PICTURE.test(url) || CLIP.test(url);
const downloadRecords = () => IDBKeyRange.bound(DOWNLOAD, `${DOWNLOAD}\uffff`);
const records = () => stored("meta", "readonly", (store) => store.getAll(downloadRecords()));
const recordOf = (id) => stored("meta", "readonly", (store) => store.get(DOWNLOAD + id));
const putRecord = (record) => stored("meta", "readwrite", (store) => store.put(record));
const filesOf = (entries) => [...new Set(entries.flatMap((entry) => entry.files))].filter(savable);

const setPin = (url, pin) =>
  stored("media", "readwrite", (store) => {
    const request = store.get(url);
    request.onsuccess = () => request.result && store.put({ ...request.result, pin });
  });

// Address -> bytes of the pinned files that have both halves, the row and the copy.
async function savedFiles() {
  const cache = (await caches.has(MEDIA)) ? await caches.open(MEDIA) : null;
  const copies = new Set(((await cache?.keys()) || []).map((request) => new URL(request.url).pathname));
  const pinned = (await rows()).filter((row) => row.pin && copies.has(row.url));
  return new Map(pinned.map((row) => [row.url, row.bytes]));
}

// Every download without its item list, with the addresses really saved. A pinned file no download names is let go.
async function listDownloads() {
  const found = await records();
  const wanted = new Set(found.flatMap((record) => record.files));
  const saved = await savedFiles();
  for (const url of saved.keys()) if (!wanted.has(url) && !pinning.has(url)) await setPin(url, false);
  return found
    .sort((a, b) => b.at - a.at)
    .map(({ entries, name, ...record }) => {
      const here = record.files.filter((url) => saved.has(url));
      return { ...record, count: entries.length, saved: here, bytes: here.reduce((sum, url) => sum + saved.get(url), 0) };
    });
}

async function putDownload({ id, title, entries, skipped }) {
  await putRecord({ name: DOWNLOAD + id, id, title, at: Date.now(), entries, files: filesOf(entries), skipped });
  return true;
}

// New item rows for a download that is still there: an answer that comes late cannot bring back a removed one.
async function changeDownload({ id, entries, skipped }) {
  const record = await recordOf(id);
  if (!record) return false;
  await putRecord({ ...record, entries, files: filesOf(entries), skipped: skipped ?? record.skipped });
  return true;
}

// In order with every other change, so the marks sent before this are in. `decided`: item paths decided on this phone.
async function readDownload({ id }) {
  const record = await recordOf(id);
  if (!record) return null;
  const saved = await savedFiles();
  const marks = await stored("meta", "readonly", (store) => store.getAllKeys(decidedMarks()));
  const decided = marks.map((name) => name.slice("decided:".length));
  return { ...record, saved: record.files.filter((url) => saved.has(url)), decided };
}

// True when the file is saved and belongs to this download; it is then pinned.
async function pinSaved(id, url) {
  const row = await stored("media", "readonly", (store) => store.get(url));
  const copy = await caches.match(url, { cacheName: MEDIA });
  const wanted = (await records()).filter((record) => record.files.includes(url));
  if (row && copy && Boolean(row.pin) !== wanted.length > 0) await setPin(url, wanted.length > 0);
  return Boolean(row && copy && wanted.some((record) => record.id === id));
}

// One file. {saved, status}: 0 is no answer; 200 without `saved` is a phone with no room. It never throws, so the page
// is not left waiting for its time limit.
async function saveFile({ id, url }) {
  if (!savable(url)) return { saved: false, status: 404 };
  pinning.add(url);
  try {
    if (await inOrder(() => pinSaved(id, url))) return { saved: true, status: 200 };
    const { response, kept } = await load(url, true);
    await kept;
    return { saved: Boolean(await inOrder(() => pinSaved(id, url))), status: response.status };
  } catch {
    return { saved: false, status: 0 };
  } finally {
    pinning.delete(url);
  }
}

// Removes a download and its files, except those another download names too.
async function dropDownload({ id }) {
  const record = await recordOf(id);
  if (!record) return true;
  await stored("meta", "readwrite", (store) => store.delete(record.name));
  const others = new Set((await records()).flatMap((other) => other.files));
  for (const url of record.files) if (!others.has(url)) await drop(url);
  return true;
}

// The owner's "Clear cached pictures": everything but the downloads.
async function clearLoose() {
  for (const row of await looseRows()) await drop(row.url);
  return true;
}

// A saved clip, whole or the part the player asks for. Without the copy the gateway is asked, as for any other clip.
async function savedClip(path, range) {
  const copy = (await fresh(path))?.copy;
  if (!copy) return fetch(path, { credentials: "same-origin", headers: range ? { Range: range } : {} });
  const body = await copy.blob();
  const type = copy.headers.get("Content-Type") || "video/mp4";
  const headers = { "Content-Type": type, "Accept-Ranges": "bytes", "Cache-Control": "no-store" };
  const [, from, to] = /^bytes=(\d*)-(\d*)$/.exec(range || "") || [];
  if (!from && !to) return new Response(body, { headers: { ...headers, "Content-Length": String(body.size) } });
  const start = from ? Number(from) : Math.max(0, body.size - Number(to));
  const end = from && to ? Math.min(Number(to), body.size - 1) : body.size - 1;
  if (start > end) return new Response(null, { status: 416, headers: { "Content-Range": `bytes */${body.size}` } });
  const part = { "Content-Length": String(end - start + 1), "Content-Range": `bytes ${start}-${end}/${body.size}` };
  return new Response(body.slice(start, end + 1, type), { status: 206, headers: { ...headers, ...part } });
}

// Only a clip's address with "?saved" is answered here: the page adds it to the clips it knows are downloaded.
self.addEventListener("fetch", (event) => {
  const { method, headers } = event.request;
  const url = new URL(event.request.url);
  if (method !== "GET" || url.origin !== self.location.origin || url.search !== "?saved") return;
  if (CLIP.test(url.pathname)) event.respondWith(savedClip(url.pathname, headers.get("range")));
});

const DOWNLOAD_MESSAGES = {
  DOWNLOAD_LIST: () => inOrder(listDownloads),
  DOWNLOAD_PUT: (data) => inOrder(() => putDownload(data)),
  DOWNLOAD_ITEMS: (data) => inOrder(() => changeDownload(data)),
  DOWNLOAD_READ: (data) => inOrder(() => readDownload(data)),
  DOWNLOAD_SAVE: (data) => saveFile(data),
  DOWNLOAD_DROP: (data) => inOrder(() => dropDownload(data)),
  MEDIA_CLEAR: () => inOrder(clearLoose),
};

// Only this origin's own pages can send these.
self.addEventListener("message", (event) => {
  const act = DOWNLOAD_MESSAGES[event.data?.type];
  if (act) event.waitUntil(act(event.data).then((value) => event.ports[0]?.postMessage(value)));
});
