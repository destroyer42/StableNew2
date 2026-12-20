// PHONE-UX-23: the lists of what the gateway has not accepted yet, kept in IndexedDB and shared by every tab and the
// service worker. A change shows at once (`shown`), is written down in the small key-value store in the same moment (the
// journal, for a page that is closed before IndexedDB is done) and is then carried out in IndexedDB, exactly once.
// Where IndexedDB cannot be used, the old store (rg.unsent, rg.rejected) stays in use as it was.

import { bus } from "./bus.js";
import { commitRecords, forgetPages, readRows } from "./outbox-db.js";
import { OLD_LISTS, finishClearing, leftBehind, moveOld, oldEntries } from "./outbox-move.js";
import { carryOut, changesTo, copyOf, rowsOf } from "./outbox-rules.js";

export const QUEUE_KEY = OLD_LISTS[0];
export const REJECTED_KEY = OLD_LISTS[1];
const JOURNAL = "rg.outbox.journal.";
const PATIENCE_MS = 4000; // a browser whose IndexedDB never answers must not keep the app from starting or sending
const PAGE = `${Date.now()}-${Math.random().toString(36).slice(2)}`;

const memory = new Map(); // the old store's lists, used if that store becomes unusable
let old = true; // until openOutbox has found IndexedDB in order
let oldBroken = false;
let trouble = false;
let shown = new Map(); // rows as they are with this page's changes, the ones not carried out yet included
let records = []; // those: {n, ops}
let count = 0;
let turn = Promise.resolve();
let channel = null;

// ``work``, or an error when it takes too long.
export const inTime = (work, ms = PATIENCE_MS) => {
  let timer;
  const late = new Promise((_, reject) => (timer = setTimeout(() => reject(new Error("no answer in time")), ms)));
  return Promise.race([work, late]).finally(() => clearTimeout(timer));
};

// One holder of ``name`` at a time across the tabs and the worker. A browser without locks has no Background Sync
// either; two tabs there can still send one entry twice, which its key makes harmless.
export const alone = (name, task) => (navigator.locks ? navigator.locks.request(name, task) : task());

function writeJournal() {
  try {
    if (records.length) localStorage.setItem(JOURNAL + PAGE, JSON.stringify(records));
    else localStorage.removeItem(JOURNAL + PAGE);
  } catch (error) {
    console.warn("outbox journal", error); // full: IndexedDB is written all the same
  }
}

function journals() {
  try {
    return Object.keys(localStorage).filter((name) => name.startsWith(JOURNAL) && name !== JOURNAL + PAGE);
  } catch {
    return [];
  }
}

// What a page closed too early had written down. A tab that is still open may own one: its records have numbers.
async function recoverJournals() {
  for (const name of journals()) {
    await commitRecords(name.slice(JOURNAL.length), JSON.parse(localStorage.getItem(name) || "[]"));
    localStorage.removeItem(name);
  }
}

// Brings IndexedDB and ``shown`` together: this page's changes are carried out and the others' are read.
function settle() {
  const done = turn.then(async () => {
    const going = [...records];
    const rows = await inTime(going.length ? commitRecords(PAGE, going) : readRows());
    records = records.filter((record) => !going.includes(record));
    for (const record of records) carryOut(rows, record.ops);
    shown = rows;
    if (!going.length) return;
    writeJournal();
    channel?.postMessage({ type: "changed" });
  });
  turn = done.catch((error) => console.warn("outbox", error)); // the records stay, and are tried again
  return done;
}

const told = new Set();
// fn(entry, state, reason): another tab or the worker had an entry answered.
export const onAnsweredElsewhere = (fn) => told.add(fn);
export const tellOthers = (entry, state, reason) => channel?.postMessage({ type: "answered", entry, state, reason });

async function heard({ data }) {
  await settle().catch(() => {});
  if (data.type === "answered") for (const fn of told) fn(data.entry, data.state, data.reason);
  bus.emit("unsent:changed");
}

// Before the first screen: it reads the lists.
export async function openOutbox(patience = PATIENCE_MS) {
  const given = { up: false };
  try {
    finishClearing();
    const move = async () => {
      await recoverJournals();
      await moveOld(given);
      await forgetPages();
      return readRows();
    };
    // Timed inside the lock too: a tab whose database hangs must not keep the next one from moving.
    shown = await inTime(alone("rg.outbox.move", () => inTime(move(), patience)), patience);
    old = false;
    trouble = false;
    if (globalThis.BroadcastChannel) {
      channel = new BroadcastChannel("rg-outbox");
      channel.onmessage = heard;
    }
  } catch (error) {
    given.up = true;
    trouble = leftBehind() || journals().length > 0; // nothing waited: there is nothing to say
    console.warn("the send list stays in the old store", error);
  }
}

// Something waits that could not be moved: "Needs you" says so.
export const notMoved = () => trouble;

function readOld(name) {
  if (!oldBroken) {
    try {
      localStorage.getItem(name);
      memory.set(name, oldEntries(name));
    } catch {
      oldBroken = true; // private browsing: the lists then live only as long as this page
    }
  }
  return memory.get(name) || [];
}

// Entries are copies: changing one changes nothing here.
export const readList = (name) => (old ? readOld(name) : rowsOf(shown, name).map((row) => copyOf(row.entry)));

export function changeList(name, change) {
  const next = change(readList(name));
  if (old) {
    memory.set(name, next);
    try {
      localStorage.setItem(name, JSON.stringify(next));
    } catch {
      oldBroken = true;
    }
  } else {
    const ops = changesTo(name, rowsOf(shown, name), next, Date.now());
    if (ops.length) {
      records.push({ n: ++count, ops });
      carryOut(shown, ops);
      writeJournal();
      settle().catch(() => {});
    }
  }
  bus.emit("unsent:changed"); // unsent.js redraws the header chip
}

// The list as every tab and the worker left it, this page's changes included and safely stored. When IndexedDB fails
// now, what this page knows: its changes are in the journal.
export async function latest(name) {
  if (!old) await settle().catch(() => {});
  return readList(name);
}

export const without = (idempotency) => (list) => list.filter((e) => e.idempotency_key !== idempotency);
