// DELETE-OWN-LANE: the PC's lane of deleted items. Its screen has two groups, "No reason yet" first; an item has its
// reasons and note at hand, to give or change at any time, and Restore. A reason or note is the same Delete again with
// what it now says, and Restore is an ordinary Keep, so the lane needs no store and no kind of record of its own.
// Deleted is no lane to move an item to: only a Delete puts one here.

import { el, toast } from "../../core/dom.js";
import { DELETED } from "../../core/lanefree.js";
import { t } from "../../core/labels.js";
import { choiceNodes, membersFor } from "../../core/lists.js";
import { amendHeld, decideUndoably } from "../../core/outbox.js";

const BY = "lanes";
let order = []; // the items' ids as the list had them when one was opened

export const isDeleted = (lane) => lane.id === DELETED;
const explained = (item) => item.reasons.length > 0 || Boolean(item.note);

// The lane's items as its screen lists them: [[title, items], …].
export const deletedGroups = (items) => [
  [t("lanes.no_reason_yet"), items.filter((item) => !explained(item))],
  [t("lanes.with_reason"), items.filter(explained)],
];

export const deletedInOrder = (items) => deletedGroups(items).flatMap(([, found]) => found);

export const forgetOrder = () => (order = []);

// The items in the order the list had them: one that gets its reason keeps its place while previous and next are used.
export function placesOf(items, item) {
  if (!order.includes(item.library_id)) order = deletedInOrder(items).map((entry) => entry.library_id);
  const at = (entry) => order.indexOf(entry.library_id);
  return items.filter((entry) => at(entry) >= 0).sort((a, b) => at(a) - at(b));
}

export const restore = (items) => decideUndoably(items.map((item) => [item, "keep", false, [], {}]), BY);

// The note and the reason chips of one deleted item. Each tap or letter is recorded at once: in the decision still held
// for Undo, else as a new one. ``recorded()`` is called after each.
export function reasonNodes(lists, item, recorded) {
  const state = { verdict: "delete", reasons: [...item.reasons], note: item.note, had: item.note };
  let held = "";
  let last = item.note; // the note of the record made last
  const box = el("div", { class: "laneline deleted-reasons", hook: "lanes.reasons" });
  const record = () => {
    const amended = held && amendHeld(held, { verdict: "delete", favorite: false, ...membersFor(lists, state) });
    if (!amended) {
      state.had = last;
      [held] = decideUndoably([[item, "delete", false, [], membersFor(lists, state)]], BY);
    }
    last = state.note.trim();
    recorded();
  };
  const draw = () => {
    const at = box.scrollLeft;
    box.replaceChildren(...choiceNodes(lists, item.media, state, { change: () => (record(), draw()), noted: record }));
    box.scrollLeft = at;
  };
  draw();
  return box;
}

export function restoreOne(item, leave) {
  restore([item]);
  toast(t("lanes.restored"));
  leave();
}
