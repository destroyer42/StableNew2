// REVIEW-LANES 3.1 to 3.4: the chip row for the item just decided. It stays until the next decision, Undo or ×, and
// tapping a chip is optional and never holds up the next swipe. Owner, 2026-11-29: "Two thin rows can be devoted to
// the new chips", and the picture gets three quarters of the screen. The first line says which item and where it went
// (with the workflow's ▸ once its lane is chosen, and ×); the second holds the chips and scrolls sideways. Why? + and
// Other… change what that line shows; they add no line. Choosing Rework, Make clip or Continue opens that workflow's
// sheet (tools.js), where the item's actions now are.
//
// While the decision is still held for Undo, a chip edits that record in place (the same idempotency key; nothing more
// is sent) and the hold starts again, up to 30 s. Afterwards a chip sends a new decision for the same item, which the
// gateway or the PC takes as replacing the first.

import { bus } from "../../core/bus.js";
import { el, toast } from "../../core/dom.js";
import { choiceNodes, laneText, mediaOf, membersFor, noteLeavingAlbum, rescueText } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { amendHeld, decideUndoably } from "../../core/outbox.js";
import { PLACES, hasTools, openTools } from "./tools.js";

const BY = "chips"; // how this row's own decisions are told apart from the next one
const row = el("div", { class: "chiprow", role: "region", "aria-label": "Chips for the last decision", hidden: "" });
let shown = null; // { item, lists, media, key, favorite, state: {verdict, reasons, note, lane, why} }

// The row's node, for the screen showing the next item to hold. A route that is not review keeps none.
export const chipRow = () => row;

export function showChips(item, verdict, favorite, key, lists) {
  const state = { verdict, reasons: [], note: "", lane: null, why: false, noting: false };
  shown = { item, lists, media: mediaOf(item), key, favorite, state };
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

function draw() {
  if (!shown) return;
  const { item, lists, media, state } = shown;
  row.className = `chiprow ${state.verdict}`;
  const title = heading();
  const place = state.verdict === "keep" && state.lane && hasTools(item, state.lane.id) ? state.lane.id : null;
  row.replaceChildren(
    el("div", { class: "chiprow-head" }, [
      el("img", { src: mediaUrl(item, "thumb"), alt: "" }),
      el("span", { class: "chiprow-title", title, text: title }),
      place ? el("button", { type: "button", class: "chiprow-open", text: PLACES[place].open, onclick: () => openTools(item, place) }) : null,
      el("button", { type: "button", class: "chiprow-close", text: "×", "aria-label": "Close the chips", onclick: hideChips }),
    ]),
    el("div", { class: "chipline" }, choiceNodes(lists, media, state, { change: send, rescue })),
  );
  row.hidden = false;
}

// The record now says what the chips say: edited while held, else decided again. A lane with a workflow, just chosen,
// opens its sheet; a rescue only parks the item there (owner decision D3).
function send(state, { parking = false } = {}) {
  const { item, lists, key } = shown;
  const before = shown.lane;
  const favorite = state.verdict === "keep" && shown.favorite;
  const members = membersFor(lists, state);
  if (!amendHeld(key, { verdict: state.verdict, favorite, ...members })) {
    noteLeavingAlbum(item.decision?.lane, members.lane);
    [shown.key] = decideUndoably([[item, state.verdict, favorite, [], members]], BY);
  }
  shown.lane = state.verdict === "keep" ? state.lane?.id : undefined;
  draw();
  if (!parking && shown.lane && shown.lane !== before) openTools(item, shown.lane);
}

// Design 3.4 and owner decision D3: the held Delete becomes a Keep in the rescue's lane with its action preselected.
// Nothing is queued; the Delete reasons stay, as what it needed rescuing from.
function rescue(found) {
  Object.assign(shown.state, { verdict: "keep", lane: { id: found.lane, ...(found.action ? { action: found.action } : {}) } });
  shown.favorite = false;
  send(shown.state, { parking: true });
  toast(`Kept for ${rescueText(shown.lists, found)}`);
}

// A review screen keeps the row (a run's grid after its last item, say); any other screen has none.
const REVIEW = /^#\/?$|^#\/(run|section|triage)\//;

export function startChips() {
  bus.on("decision:held", (keys, by) => by !== BY && hideChips());
  bus.on("decision:undone", (keys) => shown && keys.includes(shown.key) && hideChips());
  bus.on("route:start", () => {
    if (!shown) return;
    if (!REVIEW.test(location.hash || "#/")) return hideChips();
    document.body.append(row); // floats over the next screen until a triage takes it in again
  });
}
