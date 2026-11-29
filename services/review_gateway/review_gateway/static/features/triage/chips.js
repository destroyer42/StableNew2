// REVIEW-LANES 3.1 to 3.4: the chip row for the item just decided. It stays until the next decision, Undo or ×, and
// tapping a chip is optional and never holds up the next swipe. Owner, 2026-11-28: the picture must not get smaller or
// crowded, so the row is one line across the full width that scrolls sideways, in the place the six tags had (design
// section 11 allows "one line, scrolling"). Why? + and Other… change what that one line shows; they add no line.
//
// While the decision is still held for Undo, a chip edits that record in place (the same idempotency key; nothing more
// is sent) and the hold starts again, up to 30 s. Afterwards a chip sends a new decision for the same item, which the
// gateway or the PC takes as replacing the first.
//
// LANES-I (3.9): a stage group's decision is one record per member (the row's "targets"). Delete reasons after Neither
// go on every member; a lane and Keep reasons go on every kept member; "Why not the other?" puts Delete reasons on the
// members set aside. Rescue after Neither keeps the final in its lane and sets the others aside.

import { bus } from "../../core/bus.js";
import { el, toast } from "../../core/dom.js";
import { choiceNodes, laneText, mediaOf, membersFor, noteLeavingAlbum, rescueText } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { amendHeld, decideUndoably, orderHeld } from "../../core/outbox.js";

const BY = "chips"; // how this row's own decisions are told apart from the next one
const row = el("div", { class: "chiprow", role: "region", "aria-label": "Chips for the last decision", hidden: "" });
// { item, lists, media, favorite, state, targets: [{item, key, kept, favorite, pair}] }; state: {verdict, reasons,
// note, lane, why, noting, aside: the Delete reasons of the members set aside}
let shown = null;

// The row's node, for the screen showing the next item to hold. A route that is not review keeps none.
export const chipRow = () => row;

// `held` is the decision's idempotency key, or (a stage group) one target per member's record.
export function showChips(item, verdict, favorite, held, lists) {
  const targets = Array.isArray(held) ? held : [{ item, key: held, kept: verdict === "keep", favorite, pair: undefined }];
  const aside = { verdict: "delete", reasons: [], note: "", noting: false, open: false };
  const state = { verdict, reasons: [], note: "", lane: null, why: false, noting: false, aside };
  shown = { item, lists, media: mediaOf(item), favorite, state, targets };
  draw();
}

export function hideChips() {
  shown = null;
  row.hidden = true;
  row.replaceChildren();
}

function heading() {
  const { lists, media, state, favorite } = shown;
  const clip = media === "clip";
  if (state.verdict === "delete") return `${clip ? "Clip deleted" : "Deleted"} · why?`;
  return `${favorite ? "★ " : ""}${clip ? "Clip kept" : "Kept"} → ${laneText(lists, state.lane, media)}`;
}

const setAside = () => shown.state.verdict === "keep" && shown.targets.some((target) => !target.kept);

function nodes() {
  const { lists, media, state } = shown;
  if (setAside() && state.aside.open) {
    const back = el("button", { type: "button", "aria-pressed": "true", text: "‹ Lanes", onclick: () => send({ open: false }) });
    return [el("div", { class: "chips" }, [back]), ...choiceNodes(lists, media, state.aside, { change: () => send() })];
  }
  const found = choiceNodes(lists, media, state, { change: () => send(), rescue });
  if (!setAside() || state.why) return found;
  const others = shown.targets.filter((target) => !target.kept).length;
  const text = others > 1 ? "Why not the others? +" : "Why not the other? +";
  return [...found, el("div", { class: "chips" }, [el("button", { type: "button", text, onclick: () => send({ open: true }) })])];
}

function draw() {
  if (!shown) return;
  const { state, targets } = shown;
  row.className = `chiprow ${state.verdict}`;
  const title = heading();
  const pictured = (targets.find((target) => target.kept && state.verdict === "keep") || targets.at(-1)).item;
  row.replaceChildren(
    el("img", { src: mediaUrl(pictured, "thumb"), alt: "" }),
    el("span", { class: "chiprow-title", title, text: title }),
    el("div", { class: "chipline" }, nodes()),
    el("button", { type: "button", class: "chiprow-close", text: "×", "aria-label": "Close the chips", onclick: hideChips }),
  );
  row.hidden = false;
}

// What one member's record says now.
function recordFor(target) {
  const { lists, state, favorite } = shown;
  const both = shown.targets.every((other) => other.kept);
  const role = (name) => (target.pair ? { ...target.pair, role: name } : undefined);
  if (state.verdict === "delete") return { verdict: "delete", favorite: false, ...membersFor(lists, state), pair: role("neither") };
  if (target.kept) {
    const members = membersFor(lists, state);
    return { verdict: "keep", favorite: favorite && target.favorite, ...members, pair: role(both ? "both" : "chosen") };
  }
  return { verdict: "delete", favorite: false, ...membersFor(lists, state.aside), pair: role("superseded") };
}

// The records now say what the chips say: edited while held, else decided again (Keeps first, as LANES-H wants).
function send(asideChange = null) {
  if (asideChange) Object.assign(shown.state.aside, asideChange);
  const { targets } = shown;
  const records = targets.map(recordFor);
  const amended = records.map((record, i) => amendHeld(targets[i].key, record));
  const rank = (i) => (records[i].verdict === "keep" ? 0 : 1);
  const order = targets.map((target, i) => i).sort((a, b) => rank(a) - rank(b));
  if (amended.every(Boolean)) {
    orderHeld(order.map((i) => targets[i].key)); // a rescue made the final a Keep: it goes first
    shown.targets = order.map((i) => targets[i]);
  } else {
    noteLeavingAlbum(shown.item.decision?.lane, records.find((record) => record.verdict === "keep")?.lane);
    const keys = decideUndoably(
      order.map((i) => {
        const { verdict, favorite, ...members } = records[i];
        return [targets[i].item, verdict, favorite, [], members];
      }),
      BY,
    );
    shown.targets = order.map((i, at) => ({ ...targets[i], key: keys[at] }));
  }
  draw();
}

// Design 3.4 and owner decision D3: the held Delete becomes a Keep in the rescue's lane with its action preselected.
// Nothing is queued; the Delete reasons stay, as what it needed rescuing from. A group keeps its final and sets the
// others aside with the same reasons.
function rescue(found) {
  const { state, targets } = shown;
  Object.assign(state.aside, { reasons: [...state.reasons], note: state.note });
  Object.assign(state, { verdict: "keep", lane: { id: found.lane, ...(found.action ? { action: found.action } : {}) } });
  shown.favorite = false;
  shown.targets = targets.map((target, i) => ({ ...target, kept: i === targets.length - 1 }));
  send();
  toast(`Kept for ${rescueText(shown.lists, found)}`);
}

// A review screen keeps the row (a run's grid after its last item, say); any other screen has none.
const REVIEW = /^#\/?$|^#\/(run|section|triage)\//;

export function startChips() {
  bus.on("decision:held", (keys, by) => by !== BY && hideChips());
  bus.on("decision:undone", (keys) => shown && shown.targets.some((target) => keys.includes(target.key)) && hideChips());
  bus.on("route:start", () => {
    if (!shown) return;
    if (!REVIEW.test(location.hash || "#/")) return hideChips();
    document.body.append(row); // floats over the next screen until a triage takes it in again
  });
}
