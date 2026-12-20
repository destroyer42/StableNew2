// PHONE-UX-23: the send list's own IndexedDB database. Not the pictures' "rg": a picture cache that is being upgraded,
// wiped or in trouble must never stand in the way of a decision. sw-outbox.js opens the same one.

import { carryOut, rowId } from "./outbox-rules.js";

const DATABASE = "rg-outbox";
const MOVING = "moving:"; // rows on their way from the old store: no reader and no sender knows this list
const WEEK_MS = 7 * 86400000;

let database = null;

function opened() {
  database ||= new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () => {
      request.result.createObjectStore("rows", { keyPath: ["list", "key"] });
      request.result.createObjectStore("meta", { keyPath: "name" });
    };
    request.onsuccess = () => {
      const db = request.result;
      db.onversionchange = () => {
        db.close();
        database = null;
      };
      db.onclose = () => (database = null);
      resolve(db);
    };
    request.onerror = () => reject(request.error);
  }).catch((error) => {
    database = null; // the next one tries again
    throw error;
  });
  return database;
}

const answer = (request) =>
  new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });

// One transaction: all of ``work`` is kept, or none of it. Resolved only once it is on the disk.
async function transact(mode, work) {
  const db = await opened();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(["rows", "meta"], mode, { durability: "strict" });
    let result;
    transaction.oncomplete = () => resolve(result);
    transaction.onabort = () => reject(transaction.error || new Error("the write was given up"));
    work(transaction.objectStore("rows"), transaction.objectStore("meta")).then(
      (value) => (result = value),
      (error) => {
        reject(error);
        try {
          transaction.abort();
        } catch {
          // it had ended by itself
        }
      },
    );
  });
}

const mapped = (rows) => new Map(rows.map((row) => [rowId(row.list, row.key), row]));

export const readRows = () => transact("readonly", async (rows) => mapped(await answer(rows.getAll())));

// Carries out a page's records ({n, ops}), each exactly once however often it is handed in: the number of the last one
// is kept in the same transaction. Returns all rows as they then are.
export function commitRecords(page, records) {
  return transact("readwrite", async (store, meta) => {
    const name = `page:${page}`;
    const [found, last] = await Promise.all([answer(store.getAll()), answer(meta.get(name))]);
    const rows = mapped(found);
    const fresh = records.filter((record) => record.n > (last?.n || 0));
    const touched = new Set(fresh.flatMap((record) => [...carryOut(rows, record.ops)]));
    for (const id of touched) {
      if (rows.has(id)) store.put(rows.get(id));
      else store.delete(id.split("\n"));
    }
    if (fresh.length) meta.put({ name, n: fresh.at(-1).n, at: Date.now() });
    return rows;
  });
}

// The numbers of pages long gone.
export const forgetPages = () =>
  transact("readwrite", async (_rows, meta) => {
    for (const row of await answer(meta.getAll())) if (row.at < Date.now() - WEEK_MS) meta.delete(row.name);
  });

// --- the move (outbox-move.js) ---------------------------------------------------------------------------------------

// Puts copies aside under ``move``, in place of what an earlier move that never counted had left there.
export const putAside = (move, rows) =>
  transact("readwrite", async (store) => {
    for (const row of await answer(store.getAll())) if (row.list.startsWith(MOVING)) store.delete([row.list, row.key]);
    for (const row of rows) store.put({ ...row, list: `${MOVING}${move}:${row.list}` });
  });

const asideOf = (move, rows) => {
  const prefix = `${MOVING}${move}:`;
  return rows.filter((row) => row.list.startsWith(prefix)).map((row) => ({ ...row, list: row.list.slice(prefix.length) }));
};

export const readAside = (move) => transact("readonly", async (store) => asideOf(move, await answer(store.getAll())));

// Makes them the list's own. A second time finds nothing to do.
export const letIn = (move) =>
  transact("readwrite", async (store) => {
    for (const row of asideOf(move, await answer(store.getAll()))) {
      store.put(row);
      store.delete([`${MOVING}${move}:${row.list}`, row.key]);
    }
  });
