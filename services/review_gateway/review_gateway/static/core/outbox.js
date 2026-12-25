// Decisions and requests the gateway has not accepted yet: saving a decision, Undo, and what an answer changes on the
// page. PHONE-UX-23: the lists are in outbox-store.js and the sending in outbox-send.js; features import it all from here.

import { idempotencyKey } from "./api.js";
import { bus } from "./bus.js";
import { el, toast } from "./dom.js";
import { LABELS, t } from "./labels.js";
import { isRequest } from "./outbox-rules.js";
import { flush, onSending } from "./outbox-send.js";
import { QUEUE_KEY, REJECTED_KEY, changeList, onAnsweredElsewhere, readList, without } from "./outbox-store.js";
import { undoSeconds } from "./prefs.js";
import { currentTriage, findItem, key, noteDecided } from "./store.js";
import { sendInBackground } from "./sw-client.js";
import { countBox, countDown } from "./undocount.js";

// PHONE-FAST: the last decision stays on the phone as long as Settings says, so it can be undone. REVIEW-LANES: a chip that edits it
// starts the wait again, but never beyond HOLD_MAX_MS from the decision.
const undoMs = () => undoSeconds() * 1000;
const HOLD_MAX_MS = 30000;
// REVIEW-LANES 4.1: what a decision may carry besides its verdict, favourite and tags (pair: its stage group, 3.9).
const REVIEW_FIELDS = ["reasons", "note", "lane", "lists_revision", "pair", "clip_review"];

export const NOT_SAVED = LABELS.core.not_saved;
export { QUEUE_KEY, REJECTED_KEY, changeList, flush, isRequest, readList, without };

// The item's decision as a list entry says it: the review members only when they are there.
export function decisionOf(entry) {
  const decision = { verdict: entry.verdict, favorite: entry.favorite, tags: entry.tags || [] };
  for (const name of REVIEW_FIELDS) if (entry[name] !== undefined) decision[name] = entry[name];
  return decision;
}

// FAVOURITES-LOST-STARS: a Keep that says nothing about the star (``favorite`` false) leaves the one the item has; only
// UNSTAR takes it off. Without this, a favourite given a lane and then Kept to move on lost its star.
export const UNSTAR = "unstar";
export function starred(item) {
  const decision = item.state === "refused" || item.state === "rejected" ? null : item.decision;
  return Boolean(decision ? decision.verdict === "keep" && decision.favorite : item.favorite);
}
export const starAfter = (item, verdict, favorite) => verdict === "keep" && favorite !== UNSTAR && (Boolean(favorite) || starred(item));

// ``extra``: the REVIEW-LANES members (reasons, note, lane, lists_revision); a member left undefined is not sent.
export function queueDecision(item, verdict, favorite, tags, heldUntil = 0, extra = {}) {
  const entry = {
    library_id: item.library_id,
    sha256: item.sha256,
    ...decisionOf({ ...extra, verdict, favorite: starAfter(item, verdict, favorite), tags }),
    idempotency_key: idempotencyKey(),
    ...(heldUntil ? { held_until: heldUntil } : {}),
  };
  changeList(REJECTED_KEY, (list) => list.filter((e) => isRequest(e) || key(e) !== key(item)));
  changeList(QUEUE_KEY, (list) => [...list, entry]);
  item.decision = decisionOf(entry);
  item.state = "unsent";
  item.decided_at = new Date().toISOString(); // the gateway's own time replaces it when the list is read again
  item.reason_code = null;
  noteDecided([item]);
  flush();
  return entry.idempotency_key;
}

// --- undo (PHONE-FAST): the gateway has no "undecide", so the last decision (one item, or a compare's pair) is held on
// the phone for a few seconds. The next decision, leaving the page or the time running out sends it.

let undoable = null; // { keys, before, at, started, until, timer }

// Each choice is [item, verdict, favorite, tags, extra?]. Returns the records' idempotency keys, in order; ``by`` is
// passed on with "decision:held", so whoever decided can tell its own decision from another's.
export function decideUndoably(choices, by = "") {
  releaseHeld();
  const started = Date.now();
  const hold = undoMs();
  const keys = [];
  const before = [];
  for (const [item, verdict, favorite, tags, extra] of choices) {
    const copies = [item, ...findItem(key(item))];
    before.push(...copies.map((copy) => [copy, copy.decision, copy.state, copy.reason_code, copy.decided_at]));
    keys.push(queueDecision(item, verdict, favorite, tags, started + hold, extra));
    for (const copy of copies) Object.assign(copy, { decision: item.decision, state: item.state, reason_code: null, decided_at: item.decided_at });
  }
  const triage = currentTriage();
  const at = triage ? { runId: triage.runId, libraryId: triage.list[triage.index].library_id } : null;
  undoable = { keys, before, at, started, until: started + hold, timer: setTimeout(releaseHeld, hold) };
  showUndo(true);
  bus.emit("decision:held", keys, by);
  return keys;
}

// REVIEW-LANES 3.1: a chip changes a decision still held for Undo in place: the same record and idempotency key, so
// nothing more is sent. The hold starts again, up to HOLD_MAX_MS from the decision. False when it is no longer held.
export function amendHeld(idempotency, change) {
  const until = undoable ? Math.min(Date.now() + undoMs(), undoable.started + HOLD_MAX_MS) : 0;
  const held = readList(QUEUE_KEY).find((e) => e.idempotency_key === idempotency && e.held_until > Date.now());
  if (!undoable || !held || !undoable.keys.includes(idempotency) || until <= Date.now()) return false;
  const amended = { ...held, ...decisionOf({ ...held, ...change }), held_until: until };
  if (amended.verdict === "keep" && held.verdict === "keep" && held.favorite) amended.favorite = true; // no chip takes a star off
  for (const name of REVIEW_FIELDS) if (name in change && change[name] === undefined) delete amended[name];
  changeList(QUEUE_KEY, (list) =>
    list.map((e) => (e.idempotency_key === idempotency ? amended : e.held_until ? { ...e, held_until: until } : e)),
  );
  for (const copy of findItem(key(held))) copy.decision = decisionOf(amended);
  clearTimeout(undoable.timer);
  undoable.timer = setTimeout(releaseHeld, until - Date.now());
  undoable.until = until;
  bus.emit("items:changed");
  return true;
}

// LANES-I: one held decision's records in this order (a group's Keeps before its set-aside Deletes), in their places.
export function orderHeld(keys) {
  changeList(QUEUE_KEY, (list) => {
    const held = keys.map((wanted) => list.find((e) => e.idempotency_key === wanted)).filter(Boolean);
    let next = 0;
    return list.map((e) => (keys.includes(e.idempotency_key) && held[next] ? held[next++] : e));
  });
}

// Ends when what was held has been sent, or could not be.
export function releaseHeld() {
  if (undoable) clearTimeout(undoable.timer);
  undoable = null;
  showUndo(false);
  changeList(QUEUE_KEY, (list) => list.map(({ held_until, ...entry }) => entry));
  const sent = flush();
  if (document.hidden && readList(QUEUE_KEY).length) sendInBackground(); // the app may be closed before it is sent
  return sent;
}

function undo() {
  if (!undoable) return;
  const triage = currentTriage();
  const { keys, before, at, timer } = undoable;
  clearTimeout(timer);
  undoable = null;
  showUndo(false);
  changeList(QUEUE_KEY, (list) => list.filter((entry) => !keys.includes(entry.idempotency_key)));
  for (const [copy, decision, state, reason, decidedAt] of before) {
    Object.assign(copy, { decision, state, reason_code: reason, decided_at: decidedAt });
  }
  noteDecided(before.map(([copy]) => copy));
  bus.emit("decision:undone", keys); // once the items are back: a listener draws from them
  toast(t("core.undone"));
  flush();
  const index = triage && at ? triage.list.findIndex((item) => item.library_id === at.libraryId) : -1;
  if (index >= 0 && triage.runId === at.runId) {
    triage.index = index;
    bus.emit("item:restored");
  } else if (at) {
    location.hash = `#/triage/${encodeURIComponent(at.runId)}/${at.libraryId}`;
  }
}

function showUndo(visible) {
  let button = document.getElementById("undo");
  if (!button) {
    if (!visible) return;
    const words = { "aria-label": t("core.undo"), hook: "core.undo" };
    button = el("button", { type: "button", id: "undo", onclick: undo, ...words }, [t("core.undo"), countBox()]);
    document.body.append(button);
  }
  button.hidden = !visible;
  countDown(button.lastChild, visible && (() => undoable.until));
}

// --- what the gateway answered (outbox-send.js): the page's copies of the item say so --------------------------------

function answered(entry, state, reason) {
  if (isRequest(entry)) return bus.emit("outbox:sent", entry, state); // RG-160: it says nothing about the decision
  const target = key(entry);
  if (readList(QUEUE_KEY).some((e) => !isRequest(e) && key(e) === target)) return; // a newer choice still waits
  for (const item of findItem(target)) {
    item.state = state;
    item.reason_code = reason;
  }
  noteDecided(findItem(target)); // a refusal puts it back among those to review
  bus.emit("items:changed");
}

onSending({
  answered(entry, state, reason) {
    if (state === "rejected") toast(t(isRequest(entry) ? "core.request_lost" : "core.decision_lost"));
    answered(entry, state, reason);
  },
  unpaired: () => bus.emit("session:lost"),
});
onAnsweredElsewhere(answered); // another tab, or the service worker
