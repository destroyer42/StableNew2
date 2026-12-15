// Decisions and requests the gateway has not accepted yet: saving, undo, sending and the "Not saved" screen.

import { ApiError, api, idempotencyKey } from "./api.js";
import { bus } from "./bus.js";
import { actionLabel } from "./catalog.js";
import { el, show, toast } from "./dom.js";
import { LABELS, t } from "./labels.js";
import { mediaUrl } from "./media.js";
import { ratingsText } from "./clipratings.js";
import { currentTriage, findItem, key, noteDecided } from "./store.js";

// PHONE-FAST: the last decision stays on the phone this long, so it can be undone. REVIEW-LANES: a chip that edits it
// starts the wait again, but never beyond HOLD_MAX_MS from the decision.
const UNDO_MS = 8000;
const HOLD_MAX_MS = 30000;
// REVIEW-LANES 4.1: what a decision may carry besides its verdict, favourite and tags (pair: its stage group, 3.9).
const REVIEW_FIELDS = ["reasons", "note", "lane", "lists_revision", "pair", "clip_review"];

export const QUEUE_KEY = "rg.unsent";
export const REJECTED_KEY = "rg.rejected";
const ANSWERS = new Set(["pending", "applied", "refused"]);
export const NOT_SAVED = LABELS.core.not_saved;

// --- decisions not yet accepted by the gateway --------------------------------------------------------------------
// Kept on the phone and resent with the same idempotency key, so a dropped connection loses nothing. Storage is
// shared by every tab: it is re-read for each change and never overwritten with one tab's older list. A decision
// the gateway will not take is moved to a "not saved" list that stays until the owner deals with it.

const memory = new Map(); // what was last read or written, used if storage becomes unusable
let storageBroken = false;
let sending = false;
let retryTimer = 0;
let retryDelay = 2000;

export function readList(name) {
  if (!storageBroken) {
    try {
      const value = JSON.parse(localStorage.getItem(name) || "[]");
      if (Array.isArray(value)) memory.set(name, value);
    } catch {
      storageBroken = true; // private browsing: the lists then live only as long as this page
    }
  }
  return memory.get(name) || [];
}

export function changeList(name, change) {
  const next = change(readList(name));
  memory.set(name, next);
  try {
    localStorage.setItem(name, JSON.stringify(next));
  } catch {
    storageBroken = true;
  }
  showBadges();
}

export const without = (idempotency) => (list) => list.filter((e) => e.idempotency_key !== idempotency);

// A list entry is a decision, a phone action on an item, or a control request (PHONE-CONTROL 5.3), which may name no
// item at all. The last two are requests: they say nothing about an item's decision.
export const isRequest = (entry) => Boolean(entry.action || entry.control);

export function showBadges() {
  const waiting = readList(QUEUE_KEY).length;
  const badge = document.getElementById("unsent");
  badge.textContent = t("core.unsent", { n: waiting });
  badge.hidden = waiting === 0;
  const lost = readList(REJECTED_KEY).length;
  const button = document.getElementById("rejected");
  button.textContent = t("core.lost", { n: lost });
  button.hidden = lost === 0;
}

// The item's decision as a list entry says it: the review members only when they are there.
export function decisionOf(entry) {
  const decision = { verdict: entry.verdict, favorite: entry.favorite, tags: entry.tags || [] };
  for (const name of REVIEW_FIELDS) if (entry[name] !== undefined) decision[name] = entry[name];
  return decision;
}

// ``extra``: the REVIEW-LANES members (reasons, note, lane, lists_revision); a member left undefined is not sent.
export function queueDecision(item, verdict, favorite, tags, heldUntil = 0, extra = {}) {
  const entry = {
    library_id: item.library_id,
    sha256: item.sha256,
    ...decisionOf({ ...extra, verdict, favorite, tags }),
    idempotency_key: idempotencyKey(),
    ...(heldUntil ? { held_until: heldUntil } : {}),
  };
  changeList(REJECTED_KEY, (list) => list.filter((e) => isRequest(e) || key(e) !== key(item)));
  changeList(QUEUE_KEY, (list) => [...list, entry]);
  item.decision = decisionOf(entry);
  item.state = "unsent";
  item.reason_code = null;
  noteDecided([item]);
  flush();
  return entry.idempotency_key;
}

// --- undo (PHONE-FAST) --------------------------------------------------------------------------------------------
// The gateway has no "undecide", so the last decision (one item, or a compare's pair) is held on the phone for a few
// seconds. The next decision, leaving the page or the time running out sends it.

let undoable = null; // { keys, before, at, started, until, timer }
let counting = 0; // the countdown on Undo

// Each choice is [item, verdict, favorite, tags, extra?]. Returns the records' idempotency keys, in order; ``by`` is
// passed on with "decision:held", so whoever decided can tell its own decision from another's.
export function decideUndoably(choices, by = "") {
  releaseHeld();
  const started = Date.now();
  const keys = [];
  const before = [];
  for (const [item, verdict, favorite, tags, extra] of choices) {
    const copies = [item, ...findItem(key(item))];
    before.push(...copies.map((copy) => [copy, copy.decision, copy.state, copy.reason_code]));
    keys.push(queueDecision(item, verdict, favorite, tags, started + UNDO_MS, extra));
    for (const copy of copies) Object.assign(copy, { decision: item.decision, state: item.state, reason_code: null });
  }
  const triage = currentTriage();
  const at = triage ? { runId: triage.runId, libraryId: triage.list[triage.index].library_id } : null;
  undoable = { keys, before, at, started, until: started + UNDO_MS, timer: setTimeout(releaseHeld, UNDO_MS) };
  showUndo(true);
  bus.emit("decision:held", keys, by);
  return keys;
}

// REVIEW-LANES 3.1: a chip changes a decision still held for Undo in place: the same record and idempotency key, so
// nothing more is sent. The hold starts again, up to HOLD_MAX_MS from the decision. False when it is no longer held.
export function amendHeld(idempotency, change) {
  const until = undoable ? Math.min(Date.now() + UNDO_MS, undoable.started + HOLD_MAX_MS) : 0;
  const held = readList(QUEUE_KEY).find((e) => e.idempotency_key === idempotency && e.held_until > Date.now());
  if (!undoable || !held || !undoable.keys.includes(idempotency) || until <= Date.now()) return false;
  const amended = { ...held, ...decisionOf({ ...held, ...change }), held_until: until };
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

export function releaseHeld() {
  if (undoable) clearTimeout(undoable.timer);
  undoable = null;
  showUndo(false);
  changeList(QUEUE_KEY, (list) => list.map(({ held_until, ...entry }) => entry));
  flush();
}

function undo() {
  if (!undoable) return;
  const triage = currentTriage();
  const { keys, before, at, timer } = undoable;
  clearTimeout(timer);
  undoable = null;
  showUndo(false);
  changeList(QUEUE_KEY, (list) => list.filter((entry) => !keys.includes(entry.idempotency_key)));
  for (const [copy, decision, state, reason] of before) {
    Object.assign(copy, { decision, state, reason_code: reason });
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
    const left = el("span", { class: "undo-left", "aria-hidden": "true", hook: "core.undo-left" });
    const words = { "aria-label": t("core.undo"), hook: "core.undo" };
    button = el("button", { type: "button", id: "undo", onclick: undo, ...words }, [t("core.undo"), left]);
    document.body.append(button);
  }
  button.hidden = !visible;
  clearInterval(counting);
  if (!visible) return;
  // PHONE-UX-08: the seconds still held, shown on the decide screen (triage.css).
  const count = () => (button.lastChild.textContent = ` ${Math.max(1, Math.ceil((undoable.until - Date.now()) / 1000))}`);
  count();
  counting = setInterval(count, 250);
}

function requestFor(entry) {
  const { reason, held_until, ...body } = entry;
  if (!entry.control) return [entry.action ? "/api/actions" : "/api/decisions", body];
  const { control, target, params, idempotency_key } = entry; // the control route takes these and nothing else
  return ["/api/controls", { control, target, params, idempotency_key }];
}

async function send(entry) {
  const { state } = await api(...requestFor(entry));
  const known = ANSWERS.has(state) || (isRequest(entry) && state === "cancelled"); // RG-160
  if (!known) throw new Error("unreadable reply"); // keep it and try again
  return state;
}

export async function flush() {
  if (sending) return;
  sending = true;
  clearTimeout(retryTimer);
  try {
    let entry;
    while ((entry = readList(QUEUE_KEY)[0])) {
      const wait = (entry.held_until || 0) - Date.now();
      if (wait > 0) {
        retryTimer = setTimeout(flush, wait); // still undoable; what follows it waits too, to keep the order
        return;
      }
      let state;
      let reason = null;
      try {
        state = await send(entry);
      } catch (error) {
        if (error.status === 401) {
          bus.emit("session:lost");
          return;
        }
        // RG-160: "too many waiting" lasts until the PC answers them, so it is set aside rather than holding up the list.
        const busy = error.status === 429 && error.code !== "too_many_pending";
        if (!(error instanceof ApiError) || error.status >= 500 || busy) {
          retryTimer = setTimeout(flush, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 30000);
          return;
        }
        state = "rejected";
        reason = error.code;
        const lost = { ...entry, reason };
        changeList(REJECTED_KEY, (list) => [...without(lost.idempotency_key)(list), lost]);
        toast(t(isRequest(entry) ? "core.request_lost" : "core.decision_lost"));
      }
      const sent = entry.idempotency_key;
      changeList(QUEUE_KEY, without(sent));
      retryDelay = 2000;
      const target = key(entry);
      if (isRequest(entry)) {
        bus.emit("outbox:sent", entry, state); // RG-160: it says nothing about the item's decision
      } else if (!readList(QUEUE_KEY).some((e) => !isRequest(e) && key(e) === target)) {
        for (const item of findItem(target)) {
          item.state = state;
          item.reason_code = reason;
        }
        noteDecided(findItem(target)); // a refusal puts it back among those to review
        bus.emit("items:changed");
      }
    }
  } finally {
    sending = false;
  }
}

export function showRejected() {
  const retry = (entry) => {
    const { reason, ...again } = entry;
    changeList(REJECTED_KEY, without(entry.idempotency_key));
    changeList(QUEUE_KEY, (list) => [...list, again]);
    flush();
    showRejected();
  };
  const dismiss = (entry) => {
    changeList(REJECTED_KEY, without(entry.idempotency_key));
    showRejected();
  };
  const rows = readList(REJECTED_KEY).map((entry) => {
    const choice = isRequest(entry)
      ? actionLabel(entry.control || entry.action)
      : LABELS.core.choice[entry.favorite ? "favorite" : entry.verdict === "keep" ? "keep" : entry.verdict === "hold" ? "lane" : "delete"];
    const item = entry.library_id ? entry : entry.target?.item;
    return el("section", { class: "run", hook: "core.rejected-row" }, [
      el("h2", { text: t("core.was_not_saved", { choice }) }),
      el("p", { class: "muted", text: [NOT_SAVED[entry.reason] || t("core.not_accepted"), ratingsText(entry.clip_review)].filter(Boolean).join(" · ") }),
      item ? el("div", { class: "covers" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "" })]) : null,
      el("div", { class: "tools" }, [
        el("button", { type: "button", class: "primary", text: t("core.try_again"), onclick: () => retry(entry), hook: "core.retry" }),
        el("button", { type: "button", text: t("core.dismiss"), onclick: () => dismiss(entry), hook: "core.dismiss" }),
      ]),
    ]);
  });
  show(t("core.not_saved_title"), true, ...(rows.length ? rows : [el("p", { class: "muted", text: t("core.nothing_waiting"), hook: "core.nothing-waiting" })]));
}
