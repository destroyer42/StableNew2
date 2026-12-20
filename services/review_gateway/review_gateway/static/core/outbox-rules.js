// PHONE-UX-23: the rules of the send list, with no page and no storage, so they can be run under Node. The service worker
// cannot import a module, so sw-outbox.js repeats requestFor and judge; test_outbox_js.py holds the two to the same answers.

const ANSWERS = new Set(["pending", "applied", "refused"]);

// A list entry is a decision, a phone action on an item, or a control request (PHONE-CONTROL 5.3), which may name no
// item at all. The last two are requests: they say nothing about an item's decision.
export const isRequest = (entry) => Boolean(entry.action || entry.control);

// [address, body] that sends an entry.
export function requestFor(entry) {
  const { reason, held_until, ...body } = entry;
  if (!entry.control) return [entry.action ? "/api/actions" : "/api/decisions", body];
  const { control, target, params, idempotency_key } = entry; // the control route takes these and nothing else
  return ["/api/controls", { control, target, params, idempotency_key }];
}

// What an answer means. ``status`` 0: none came. {next: "done", state, reason}, {next: "unpaired"}, or {next: "retry"}:
// the entry stays and is sent again with the same key.
export function judge(entry, status, data) {
  if (status === 401) return { next: "unpaired" };
  if (status >= 200 && status < 300) {
    const known = ANSWERS.has(data.state) || (isRequest(entry) && data.state === "cancelled"); // RG-160
    return known ? { next: "done", state: data.state, reason: null } : { next: "retry" }; // unreadable: try again
  }
  // RG-160: "too many waiting" lasts until the PC answers them, so it is set aside rather than holding up the list.
  const busy = status === 429 && data.error !== "too_many_pending";
  if (!status || status >= 500 || busy) return { next: "retry" };
  return { next: "done", state: "rejected", reason: data.error || "failed" };
}

// --- rows: {list, key, order, entry}, in a Map by rowId -----------------------------------------------------------

export const rowId = (list, key) => `${list}\n${key}`;
export const copyOf = (value) => JSON.parse(JSON.stringify(value));
export const rowsOf = (rows, list) => [...rows.values()].filter((row) => row.list === list).sort((a, b) => a.order - b.order);

// What turns ``rows`` (one list's) into ``next``. It names entries one by one, so that it can be carried out on a list
// which another tab or the worker has changed in between. Entries already there keep the places they share.
export function changesTo(list, rows, next, now) {
  const before = new Map(rows.map((row) => [row.key, row]));
  const wanted = new Map(next.map((entry) => [entry.idempotency_key, copyOf(entry)]));
  const places = [...wanted.keys()].filter((key) => before.has(key)).map((key) => before.get(key).order);
  places.sort((a, b) => a - b);
  let last = Math.max(now, ...rows.map((row) => row.order + 1));
  const ops = rows.filter((row) => !wanted.has(row.key)).map((row) => ({ op: "delete", list, key: row.key }));
  for (const [key, entry] of wanted) {
    const old = before.get(key);
    const order = old ? places.shift() : last++;
    if (!old) ops.push({ op: "add", list, key, order, entry });
    else if (old.order !== order || JSON.stringify(old.entry) !== JSON.stringify(entry)) {
      ops.push({ op: "change", list, key, order, entry });
    }
  }
  return ops;
}

// Carries them out; the ids of the rows touched. A "change" never brings back a row that has gone: it was sent.
export function carryOut(rows, ops) {
  const touched = new Set();
  for (const { op, list, key, order, entry } of ops) {
    const id = rowId(list, key);
    if (op === "change" && !rows.has(id)) continue;
    if (op === "delete") rows.delete(id);
    else rows.set(id, { list, key, order, entry });
    touched.add(id);
  }
  return touched;
}
