// A phone for test_outbox_js.py, with no browser: one origin's storage, locks and channel, shared by "tabs" (copies of
// static/core/, each its own set of modules) and the service worker's real script. Faults are switched on by name.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import vm from "node:vm";

const later = (fn) => setImmediate(fn);
export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// writes: how many more IndexedDB write transactions go through. stopAt: the small store dies at this write.
export const faults = { open: false, hang: false, writes: Infinity, badRead: false, stopAt: "" };

// --- IndexedDB: whole transactions, one after another, on one disk
export const disk = { rows: new Map(), meta: new Map() };
const keyOf = { rows: (row) => JSON.stringify([row.list, row.key]), meta: (row) => row.name };
const idOf = (key) => (Array.isArray(key) ? JSON.stringify(key) : key);
let line = Promise.resolve();

function transaction(mode) {
  const tx = { error: null };
  const work = {};
  let open = 0, ended = false, begin, finish;
  const started = new Promise((resolve) => (begin = resolve));
  const turn = () =>
    new Promise((resolve) => {
      finish = resolve;
      Object.assign(work, { rows: new Map(disk.rows), meta: new Map(disk.meta) });
      begin();
      later(check);
    });
  line = line.then(turn);
  const end = (kept) => {
    if (ended) return;
    ended = true;
    if (kept && mode === "readwrite") Object.assign(disk, work);
    if (kept) tx.oncomplete?.();
    else tx.onabort?.();
    finish();
  };
  function check() {
    if (open || ended) return;
    if (mode === "readwrite" && faults.writes-- <= 0) {
      tx.error = new Error("the disk is full");
      end(false);
    } else end(true);
  }
  tx.abort = () => end(false);
  tx.objectStore = (name) => {
    const ask = (act) => {
      const request = {};
      open += 1;
      started.then(() =>
        later(() => {
          request.result = act(work[name]);
          request.onsuccess?.();
          open -= 1;
          later(check);
        }),
      );
      return request;
    };
    return {
      getAll: () => ask((rows) => structuredClone([...rows.values()]).slice(faults.badRead && mode === "readonly" ? 1 : 0)),
      get: (key) => ask((rows) => structuredClone(rows.get(idOf(key)))),
      put: (row) => {
        const kept = structuredClone(row);
        return ask((rows) => void rows.set(keyOf[name](kept), kept));
      },
      delete: (key) => ask((rows) => void rows.delete(idOf(key))),
    };
  };
  return tx;
}

const indexedDB = {
  open() {
    const request = {};
    if (faults.hang) return request;
    later(() => {
      if (faults.open) {
        request.error = new Error("no IndexedDB here");
        request.onerror();
        return;
      }
      request.result = { transaction: (_stores, mode) => transaction(mode), createObjectStore() {}, close() {} };
      request.onsuccess();
    });
    return request;
  },
};

// --- the small key-value store: its names are its own properties, as in a browser
function died(name) {
  if (faults.stopAt && name.startsWith(faults.stopAt)) throw new Error(`stopped at ${name}`);
}
class Small {
  getItem(name) {
    return Object.hasOwn(this, name) ? this[name] : null;
  }
  setItem(name, value) {
    died(name);
    this[name] = String(value);
  }
  removeItem(name) {
    died(name);
    delete this[name];
  }
}
export const small = new Small();

// --- one lock holder at a time
const held = new Map();
const locks = {
  request(name, task) {
    const mine = (held.get(name) || Promise.resolve()).then(task);
    held.set(name, mine.catch(() => {}));
    return mine;
  },
};

// --- the gateway: it records a key once. ``posts`` is every request that reached it.
export const gateway = { posts: [], records: new Map(), down: false, loseReply: 0, busy: 0, most: 0, answer: null };
async function fetch(path, { body }) {
  if (gateway.down) throw new TypeError("Failed to fetch");
  const sent = JSON.parse(body);
  gateway.most = Math.max(gateway.most, ++gateway.busy);
  await sleep(3);
  gateway.busy -= 1;
  gateway.posts.push(sent.idempotency_key);
  const refused = gateway.answer?.(sent);
  if (refused) return new Response(JSON.stringify({ error: refused[1] }), { status: refused[0] });
  if (!gateway.records.has(sent.idempotency_key)) gateway.records.set(sent.idempotency_key, { path, ...sent });
  if (gateway.loseReply-- > 0) throw new TypeError("connection reset");
  return new Response(JSON.stringify({ state: "pending" }), { status: 200 });
}

export const syncs = [];
const registration = { sync: { register: async (tag) => void syncs.push(tag) } };
const navigator = { locks, serviceWorker: { getRegistration: async () => registration } };
for (const [name, value] of Object.entries({ indexedDB, localStorage: small, navigator, fetch })) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
}

// --- a tab: a fresh copy of the page's modules; the worker: sw-outbox.js as it is served
const [, , staticRoot, ...tabs] = process.argv;
export async function tab() {
  const root = pathToFileURL(`${tabs.shift()}/`).href;
  const load = (name) => import(`${root}${name}`);
  const [store, send, rules] = [await load("outbox-store.js"), await load("outbox-send.js"), await load("outbox-rules.js")];
  const answers = [];
  send.onSending({ answered: (entry, state, reason) => answers.push([entry.idempotency_key, state, reason]), unpaired() {} });
  store.onAnsweredElsewhere((entry, state) => answers.push([entry.idempotency_key, state, "elsewhere"]));
  await store.openOutbox(300);
  const keys = (name) => store.readList(name).map((entry) => entry.idempotency_key);
  const add = (...entries) => store.changeList(store.QUEUE_KEY, (list) => [...list, ...entries]);
  const lists = { waiting: () => keys(store.QUEUE_KEY), refused: () => keys(store.REJECTED_KEY) };
  return { ...store, ...send, rules, answers, add, ...lists };
}
export function worker() {
  const self = { addEventListener() {} };
  const context = vm.createContext({ indexedDB, navigator, fetch, setTimeout, AbortSignal, BroadcastChannel, self });
  const source = readFileSync(`${staticRoot}/sw-outbox.js`, "utf-8");
  return vm.runInContext(`${source};({ send: sendWaiting, request: outboxRequest, judge: outboxJudge })`, context);
}

const DECISION = { sha256: "a", verdict: "keep", favorite: false, tags: [] };
export const entry = (key, more = {}) => ({ library_id: `lib-${key}`, ...DECISION, idempotency_key: key, ...more });
export const seed = (unsent, rejected = []) => {
  small.setItem("rg.unsent", JSON.stringify(unsent.map((key) => entry(key))));
  small.setItem("rg.rejected", JSON.stringify(rejected.map((key) => entry(key, { reason: "unknown_item" }))));
};
export const oldKeys = (name) => JSON.parse(small.getItem(name) || "[]").map((one) => one.idempotency_key);
export const stored = () => [...disk.rows.values()].sort((a, b) => a.order - b.order).map((row) => `${row.list}/${row.key}`);
export const report = (value) => process.stdout.write(`${JSON.stringify(value)}\n`, () => process.exit(0));
