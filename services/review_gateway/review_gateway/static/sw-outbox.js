
// PHONE-UX-23: the service worker's part of the send list. Like sw-media.js it is added to the end of sw.js. When the
// signal is back and the app is closed, the browser's Background Sync wakes the worker, which sends what waits: the same
// list, order and idempotency keys as core/outbox-send.js, under the same lock, so one sender works at a time.

const OUTBOX_GRACE_MS = 1500; // outbox-send.js
const OUTBOX_PATIENCE_MS = 60000; // a request with no answer must not keep the app from sending
const OUTBOX_STATES = ["pending", "applied", "refused"];

// One transaction on the list's database (core/outbox-db.js); what the request that ``act`` returns read.
function outboxDo(mode, act) {
  return new Promise((resolve, reject) => {
    const opening = indexedDB.open("rg-outbox", 1);
    opening.onupgradeneeded = () => {
      opening.result.createObjectStore("rows", { keyPath: ["list", "key"] });
      opening.result.createObjectStore("meta", { keyPath: "name" });
    };
    opening.onerror = () => reject(opening.error);
    opening.onsuccess = () => {
      const db = opening.result;
      const transaction = db.transaction("rows", mode, { durability: "strict" });
      const request = act(transaction.objectStore("rows"));
      transaction.oncomplete = () => (db.close(), resolve(request.result));
      transaction.onabort = () => (db.close(), reject(transaction.error));
    };
  });
}

// requestFor and judge: as in core/outbox-rules.js, which a worker that is not a module cannot import.
function outboxRequest(entry) {
  const { reason, held_until, ...body } = entry;
  if (!entry.control) return [entry.action ? "/api/actions" : "/api/decisions", body];
  const { control, target, params, idempotency_key } = entry;
  return ["/api/controls", { control, target, params, idempotency_key }];
}

function outboxJudge(entry, status, data) {
  if (status === 401) return { next: "unpaired" };
  if (status >= 200 && status < 300) {
    const asked = Boolean(entry.action || entry.control);
    const known = OUTBOX_STATES.includes(data.state) || (asked && data.state === "cancelled");
    return known ? { next: "done", state: data.state, reason: null } : { next: "retry" };
  }
  if (!status || status >= 500 || (status === 429 && data.error !== "too_many_pending")) return { next: "retry" };
  return { next: "done", state: "rejected", reason: data.error || "failed" };
}

async function outboxAsk(entry) {
  const [path, body] = outboxRequest(entry);
  try {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Review-Gateway": "1", "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(OUTBOX_PATIENCE_MS),
    });
    return outboxJudge(entry, response.status, await response.json().catch(() => ({})));
  } catch {
    return outboxJudge(entry, 0, {});
  }
}

// Off the list; a refusal goes to "Needs you" in the same transaction.
const outboxDone = (row, state, reason) =>
  outboxDo("readwrite", (store) => {
    if (state === "rejected") {
      store.put({ list: "rg.rejected", key: row.key, order: Date.now(), entry: { ...row.entry, reason } });
    }
    return store.delete([row.list, row.key]);
  });

// Milliseconds until the first entry may go, or 0 when nothing is left to do.
async function outboxSendAll() {
  for (;;) {
    const rows = (await outboxDo("readonly", (store) => store.getAll())).filter((row) => row.list === "rg.unsent");
    const row = rows.sort((a, b) => a.order - b.order)[0];
    if (!row) return 0;
    const wait = row.entry.held_until ? row.entry.held_until + OUTBOX_GRACE_MS - Date.now() : 0;
    if (wait > 0) return wait;
    const { next, state, reason } = await outboxAsk(row.entry);
    if (next === "unpaired") return 0; // the app says so when it is opened; the entries stay
    if (next === "retry") throw new Error("not sent yet"); // the browser tries again later
    await outboxDone(row, state, reason);
    const channel = new BroadcastChannel("rg-outbox");
    channel.postMessage({ type: "answered", entry: row.entry, state, reason });
    channel.close();
  }
}

// The lock is let go while a decision can still be undone: the app may be open and want to send.
async function sendWaiting() {
  if (!navigator.locks) return;
  let wait;
  while ((wait = await navigator.locks.request("rg.outbox.send", outboxSendAll))) {
    await new Promise((resolve) => setTimeout(resolve, wait));
  }
}

self.addEventListener("sync", (event) => {
  if (event.tag === "rg-outbox") event.waitUntil(sendWaiting());
});
