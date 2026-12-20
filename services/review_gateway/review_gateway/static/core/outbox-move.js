// PHONE-UX-23: the move of the waiting entries from the browser's small key-value store (rg.unsent, rg.rejected) to
// IndexedDB. Copies are put aside where no sender looks, read back and compared. Only then one small write, the mark,
// makes them count; the old lists are cleared after it and the copies let in. So wherever it stops, the next start goes
// on with either the old lists or the copies, never both and never neither.

import { letIn, putAside, readAside } from "./outbox-db.js";
import { copyOf } from "./outbox-rules.js";

export const OLD_LISTS = ["rg.unsent", "rg.rejected"];
const MARK = "rg.outbox.moved"; // "<move>", then "<move>:cleared"

const text = (name) => {
  try {
    return localStorage.getItem(name);
  } catch {
    return null; // private browsing: there is no old store
  }
};

export function oldEntries(name) {
  try {
    const found = JSON.parse(text(name) || "[]");
    return Array.isArray(found) ? found : [];
  } catch {
    return [];
  }
}

// Whether the old store, or a move that was not finished, still holds something.
export const leftBehind = () => Boolean(text(MARK)) || OLD_LISTS.some((name) => oldEntries(name).length);

// The old lists whose copies count are cleared before anything new can be written to them. Needs no IndexedDB.
export function finishClearing() {
  const move = text(MARK);
  if (!move || move.endsWith(":cleared")) return;
  for (const name of OLD_LISTS) localStorage.removeItem(name);
  localStorage.setItem(MARK, `${move}:cleared`);
}

async function finishMove() {
  finishClearing();
  const move = text(MARK);
  if (!move) return;
  await letIn(move.slice(0, -":cleared".length));
  localStorage.removeItem(MARK);
}

function rowsToMove() {
  const now = Date.now();
  return OLD_LISTS.flatMap((list) => {
    const byKey = new Map(oldEntries(list).map((entry) => [entry?.idempotency_key, entry]));
    if ([...byKey.keys()].some((key) => typeof key !== "string" || !key)) throw new Error("an entry has no key");
    return [...byKey].map(([key, entry], index) => ({ list, key, order: now + index, entry }));
  });
}

const same = (rows) => JSON.stringify(rows.map((row) => [row.list, row.key, row.order, row.entry]).sort());

// Throws when a step fails; nothing is lost then. ``given.up`` is set by a caller that no longer waits: from then on the
// old store is in use again, and must not be cleared.
export async function moveOld(given) {
  const check = () => {
    if (given.up) throw new Error("the move took too long");
  };
  check();
  await finishMove();
  const before = OLD_LISTS.map(text);
  const rows = rowsToMove();
  if (!rows.length) return;
  const move = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  await putAside(move, rows);
  if (same(await readAside(move)) !== same(copyOf(rows))) throw new Error("the copies are not the same");
  check();
  if (OLD_LISTS.some((name, index) => text(name) !== before[index])) throw new Error("the old list changed meanwhile");
  localStorage.setItem(MARK, move); // from here the copies count
  await finishMove();
}
