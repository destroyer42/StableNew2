// LANE-FREE (REVIEW_GATEWAY section 32): the lane of the item on screen, whether or not it is decided. A lane chosen for
// an item that is not decided is a "hold": it waits in the lane with no Keep or Delete. On a decided one it is the same
// verdict again with the new lane. All of it is on only while the PC's lists say it takes a hold (lane_hold, which the
// gateway must take too); without that the page works as before.

import { section } from "./catalog.js";
import { closeSheet, el, toast } from "./dom.js";
import { openSheet } from "./kit/sheet.js";
import { t } from "./labels.js";
import { laneChips, laneText, mediaOf, membersFor, noteLeavingAlbum, reviewLists } from "./lists.js";
import { decideUndoably } from "./outbox.js";
import { key } from "./store.js";

export const LANE_BY = "lane"; // how these decisions are told apart ("decision:held")

export function holdLists() {
  const lists = reviewLists();
  return lists && lists.body.lane_hold === true ? lists : null;
}

export const defaultLane = (lists, item) => lists.body.default_lane?.[mediaOf(item)] || "gallery";

// DELETE-OWN-LANE: the PC's lane of deleted items. What it lists is deleted, not kept, so it says nothing of where an
// item stands, and it is no lane to move one to.
export const DELETED = "deleted";

// The item's entry in the PC's "lanes" section (its pages included), or null.
function listedIn(item) {
  const wanted = key(item);
  for (const lane of section("lanes")?.body?.lanes || []) {
    if (lane.id === DELETED) continue;
    const more = Array.from({ length: Math.max(0, (lane.pages || 1) - 1) }, (_, at) => section(`lanes/${lane.id}/${at + 2}`)?.body);
    const items = [...lane.items, ...more.filter((body) => body?.lane === lane.id).flatMap((body) => body.items)];
    const found = items.find((entry) => key(entry) === wanted);
    if (found) return { ...found, lane: lane.id };
  }
  return null;
}

const laneMember = (id, action, album) => ({
  id,
  ...(action ? { action } : {}),
  ...(album ? { album: { name: album } } : {}),
});

// Where the item stands: {verdict: "keep" | "delete" | "hold" | "", favorite, lane: a lane member or null}. This
// phone's own record says it first; the PC's lanes section says what was done on the PC.
export function standing(lists, item) {
  const decision = item.state === "refused" || item.state === "rejected" ? null : item.decision;
  if (item.laneState && item.lane === DELETED && !decision) return { verdict: "delete", lane: null };
  if (item.laneState && !decision) {
    // An item of a lane screen.
    return { verdict: item.held ? "hold" : "keep", favorite: Boolean(item.favorite), lane: laneMember(item.lane, item.action, item.album) };
  }
  if (decision?.verdict === "delete") return { verdict: "delete", lane: null };
  const listed = decision?.verdict === "keep" ? null : listedIn(item);
  let verdict = decision?.verdict || "";
  if (listed && !listed.held) verdict = "keep";
  else if (listed && !verdict) verdict = "hold";
  const lane = decision?.lane || (listed ? laneMember(listed.lane, listed.action, listed.album) : null);
  const favorite = decision ? Boolean(decision.favorite) : Boolean(listed?.favorite);
  return { verdict, favorite, lane: lane || (verdict === "keep" ? { id: defaultLane(lists, item) } : null) };
}

// What a Keep carries so the item stays in the lane it is in (lanes are independent of the verdict), and, for one that
// is kept already, why it was kept or rescued: the PC writes a decision from what it is sent, so a Keep that left the
// reasons and the note out would lose them.
export function keepMembers(lists, item) {
  const { verdict, lane } = standing(lists, item);
  if (!lane) return {};
  const kept = (verdict === "keep" && !["refused", "rejected"].includes(item.state) && item.decision) || {};
  const said = verdict === "keep" ? membersFor(lists, { verdict, reasons: kept.reasons || item.reasons || [], note: kept.note || item.note || "" }) : {};
  return { ...(said.reasons ? { reasons: said.reasons } : {}), ...(said.note ? { note: said.note } : {}), lane, lists_revision: lists.revision };
}

// A Keep in a lane that holds its Immich upload (Rework): what to say about it, else "".
export function waitsText(lists, lane) {
  const entry = lists.body.lanes.find((other) => other.id === lane?.id);
  return entry?.upload === "on_leave" ? t("core.immich_waits", { lane: entry.label }) : "";
}

// Puts ``item`` in ``lane`` ({id, album?}) and leaves what was decided as it is. False when nothing was done.
export function chooseLane(item, lane) {
  const lists = holdLists();
  if (!lists) return false;
  const now = standing(lists, item);
  if (now.verdict === "delete") {
    toast(t("core.keep_to_lane"));
    return false;
  }
  if (now.lane?.album) noteLeavingAlbum(now.lane, lane);
  let choice;
  if (now.verdict === "keep") {
    const kept = (item.state === "refused" || item.state === "rejected" ? null : item.decision) || {};
    const reasons = kept.reasons || item.reasons || [];
    const members = membersFor(lists, { verdict: "keep", reasons, note: kept.note || "", lane });
    if (kept.pair) members.pair = kept.pair;
    choice = [item, "keep", now.favorite, kept.tags || [], members];
  } else {
    choice = [item, "hold", false, [], { lane, lists_revision: lists.revision }];
  }
  decideUndoably([choice], LANE_BY);
  toast(`${laneText(lists, lane, mediaOf(item))}${now.verdict === "keep" ? "" : t("core.lane_not_decided")}`);
  return true;
}

// The lanes as a sheet, for a view with no room for the chips (a compare). ``chosen(lane)`` once one is taken.
export function laneSheet(item, title, chosen) {
  const lists = holdLists();
  if (!lists) return;
  const now = standing(lists, item);
  if (now.verdict === "delete") return toast(t("core.keep_to_lane"));
  openSheet(
    { title },
    laneChips(lists, mediaOf(item), now.lane?.id, (lane) => {
      closeSheet();
      if (chooseLane(item, lane)) chosen(lane);
    }),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "chips.sheet-close" })]),
  );
}
