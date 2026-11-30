// What the page holds about items: the runs read from the gateway, the filter, the triage in progress.

import { api } from "./api.js";
import { bus } from "./bus.js";
import { closeSheet } from "./dom.js";
import { isHeld, isStageGroup, memberNeedsReview, membersOf } from "./groups.js";
import { mediaPath } from "./media.js";
import { markDecided } from "./media-cache.js";
import { QUEUE_KEY, REJECTED_KEY, decisionOf, isRequest, readList } from "./outbox.js";
import { slots } from "./slots.js";

const runItems = new Map(); // run_id -> items
let filter = "todo";
let triage = null; // { runId, list, index, tags, lockedUntil }

// Other modules read and change the state above only through these.
export const itemsOf = (runId) => runItems.get(runId);
export const allItems = () => [...runItems.values()];
export const currentFilter = () => filter;
export const setFilter = (value) => {
  filter = value;
};
export const currentTriage = () => triage;
export const setTriage = (value) => {
  triage = value;
};

export const key = (item) => `${item.library_id}/${item.sha256}`;

// A group is a named batch ("batch:<id>", N5) or an output run folder; batch names come from the server.
const groupNames = new Map();
export const groupName = (id) => groupNames.get(id);
export const setGroupName = (id, name) => groupNames.set(id, name);

// Every copy of an item on the page, a stage group's members included.
export function findItem(wanted) {
  const found = [];
  const every = (items) => items.flatMap((i) => (isStageGroup(i) ? [i, ...i.group.members] : [i]));
  for (const items of runItems.values()) found.push(...every(items).filter((i) => key(i) === wanted));
  if (triage) found.push(...every(triage.list).filter((i) => key(i) === wanted));
  return found;
}

function overlayUnsent(items) {
  for (const entry of readList(REJECTED_KEY).filter((e) => !isRequest(e))) {
    for (const item of items.filter((i) => key(i) === key(entry) && i.state === "undecided")) {
      item.decision = decisionOf(entry);
      item.state = "rejected";
      item.reason_code = entry.reason;
    }
  }
  for (const entry of readList(QUEUE_KEY).filter((e) => !isRequest(e))) {
    for (const item of items.filter((i) => key(i) === key(entry))) {
      item.decision = decisionOf(entry);
      item.state = "unsent";
      item.reason_code = null;
    }
  }
  slots.ask("items.overlay", { items });
  return items;
}

// REVIEW-LANES 3.9: a job's stage versions of one picture are one entry (core/groups.js); its members are overlaid too.
export async function loadRun(runId) {
  const data = await api(`/api/runs/${encodeURIComponent(runId)}?groups=1`);
  if (data.name) groupNames.set(runId, data.name);
  const items = overlayUnsent(data.items);
  overlayUnsent(items.filter(isStageGroup).flatMap(membersOf));
  runItems.set(runId, items);
  noteDecided(items);
  return items;
}

// A stage group is to review while any of its members is, and none is held in a lane (LANE-FREE).
export const needsReview = (item) => !isHeld(item) && membersOf(item).some(memberNeedsReview);

// Which saved pictures may go first when the phone's cache is full.
export const noteDecided = (items) => markDecided(items.map((item) => [mediaPath(item), !needsReview(item)]));

// Sent for rework: the item counts as reviewed at once; a refusal puts it back.
export function markRework(item, sent) {
  for (const copy of [item, ...findItem(key(item))]) {
    if (sent && needsReview(copy)) {
      copy.before = copy.state;
      copy.state = "rework";
    } else if (!sent && copy.state === "rework" && copy.before) {
      copy.state = copy.before;
    }
  }
  noteDecided([item]);
  bus.emit("items:changed");
}

export function closeAfterRework(item) {
  closeSheet();
  bus.emit("rework:closed", item);
}
