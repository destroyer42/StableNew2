// What is chosen on a pack's screen: its rows, a row's words for this run, the run's settings. It is kept for the
// tab (a page reload does not lose it) and across a pack that changed on the PC: the settings always, a row and what
// was set for it only where the row reads as it did when it was chosen. The screen says when something was left out.

import { t } from "../../core/labels.js";

const STORE = "rg.pack.choices"; // sessionStorage: pack id -> the state, with ``rows`` as a list
// pack id -> {digest, rows: Set, edits: {row: {positive?, negative?}}, values, slots: {row: {name: values}},
// units: {row: {face?, pose?}}, extras?, seen: {row: a mark of all it held}, note?: what the screen says about a
// changed pack until it is opened again}
const choices = new Map();

try {
  for (const [id, state] of Object.entries(JSON.parse(sessionStorage.getItem(STORE) || "{}"))) {
    choices.set(id, { ...state, rows: new Set(state.rows) });
  }
} catch {
  /* nothing kept, or not readable: the screens start empty */
}
// A phone ends a tab in the background without ``pagehide``, so it is written when the page is hidden too.
function save() {
  try {
    const all = [...choices].map(([id, state]) => [id, { ...state, rows: [...state.rows] }]);
    sessionStorage.setItem(STORE, JSON.stringify(Object.fromEntries(all)));
  } catch {
    /* no room or no storage: the choices last as long as the page */
  }
}
addEventListener("pagehide", save);
document.addEventListener("visibilitychange", () => document.visibilityState === "hidden" && save());

// A short mark of a text: two 32-bit sums, so a row's whole words need not be kept to see that they changed.
function markOf(text) {
  let a = 5381;
  let b = 52711;
  for (let at = 0; at < text.length; at += 1) {
    const code = text.charCodeAt(at);
    a = (Math.imul(a, 33) ^ code) >>> 0;
    b = (Math.imul(b, 31) + code) >>> 0;
  }
  return `${text.length}.${a.toString(36)}.${b.toString(36)}`;
}

// What each row holds as the PC sent it whole (its words, LoRAs, slots and so on); a row whose page is not here has no
// mark and is never taken to be the same.
function readsAs(rows) {
  const marks = {};
  for (const { model: _, ...row } of rows) if (row.known) marks[row.index] = markOf(JSON.stringify(row));
  return marks;
}

// ``rows``: the pack's rows as its screen shows them (the whole rows of its pages).
export function stateOf(pack, rows) {
  const kept = choices.get(pack.id);
  const now = readsAs(rows);
  if (kept && kept.next === pack.digest) kept.digest = pack.digest; // this phone saved words in it
  if (kept && kept.digest === pack.digest) {
    kept.seen = now;
    delete kept.note; // it was said when the pack was opened last
    return kept;
  }
  // Rows are found by their number, so one is kept only where that number still reads the same.
  const same = (index) => kept?.seen?.[index] !== undefined && kept.seen[index] === now[index];
  const only = (map = {}) => Object.fromEntries(Object.entries(map).filter(([index]) => same(index)));
  const before = kept ? new Set([...kept.rows, ...[kept.edits, kept.slots, kept.units].flatMap((map) => Object.keys(map || {}).map(Number))]) : new Set();
  const fresh = {
    digest: pack.digest,
    rows: new Set([...(kept?.rows || [])].filter(same)),
    edits: only(kept?.edits),
    values: { ...kept?.values },
    slots: only(kept?.slots),
    units: only(kept?.units),
    ...(kept?.extras === undefined ? {} : { extras: kept.extras }),
    seen: now,
  };
  const left = [...before].filter((index) => !same(index)).length;
  if (kept && (before.size || Object.keys(fresh.values).length)) {
    fresh.note = left ? t("create.pack_changed_some", { n: left }) : t("create.pack_changed_kept");
  }
  choices.set(pack.id, fresh);
  return fresh;
}

// PHONE-UX-18C: the screen set up as a run was (Create > Recent).
export function restorePack(id, digest, params) {
  const slots = {};
  for (const { row, name, values } of params.row_slots || []) slots[row] = { ...slots[row], [name]: values };
  const units = {};
  for (const { row, kind, picture, ...rest } of params.row_units || []) units[row] = { ...units[row], [kind]: picture, ...rest };
  const state = { digest, rows: new Set(params.rows), edits: { ...params.row_edits }, values: { ...params.settings }, slots, units };
  choices.set(id, state);
}
