// What the page holds about items: the runs read from the gateway, the filter, the triage in progress.

import { bus } from "./bus.js";
import { closeSheet } from "./dom.js";
import { isHeld, isStageGroup, memberNeedsReview, membersOf } from "./groups.js";
import { mediaPath } from "./media.js";
import { markDecided, storedRun } from "./media-cache.js";
import { QUEUE_KEY, REJECTED_KEY, decisionOf, isRequest, readList } from "./outbox.js";
import { readPages } from "./pages.js";
import { slots } from "./slots.js";

const PAGE = 60; // entries of a run read at a time
const runItems = new Map(); // run_id -> items
const runPages = new Map(); // run_id -> {next, totals, waiting}: where reading stands, what the gateway counted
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

// PHONE-UX-24: with no answer from the gateway, a downloaded run is read from the phone. Its item list is as old as the
// download, so what this phone has decided since is laid over it: it must not come up for review again. A decision that
// was refused is not such a one; overlayUnsent puts it back.
async function readStored(runId, error) {
  const run = error.offline || error.status >= 500 ? await storedRun(runId) : null;
  if (!run) throw error;
  const refused = new Set(readList(REJECTED_KEY).filter((e) => !isRequest(e)).map(key));
  for (const item of [...run.items, ...run.items.flatMap(membersOf)]) {
    if (memberNeedsReview(item) && run.decided.has(mediaPath(item)) && !refused.has(key(item))) item.state = "pending";
  }
  return { items: run.items, next: null, totals: null, name: runId.startsWith("batch:") ? run.title : null };
}

// REVIEW-LANES 3.9: a job's stage versions of one picture are one entry (core/groups.js); its members are overlaid too.
async function readRun(runId, want, after) {
  const data = await readPages(`/api/runs/${encodeURIComponent(runId)}`, { groups: "1" }, "items", want, after).catch((error) =>
    readStored(runId, error),
  );
  if (data.name) groupNames.set(runId, data.name);
  const waiting = data.items.filter(needsReview).map(key); // as the gateway has them, before what is unsent here
  overlayUnsent(data.items);
  overlayUnsent(data.items.filter(isStageGroup).flatMap(membersOf));
  noteDecided(data.items);
  return { items: data.items, waiting: new Set(waiting), next: data.next, totals: data.totals };
}

// The first ``want`` entries of a run (every one when not said), and never fewer than are held already.
export async function loadRun(runId, want = Infinity) {
  const size = () => runItems.get(runId)?.length || 0;
  let read;
  let asked;
  do {
    asked = Math.max(want, size());
    read = await readRun(runId, asked);
  } while (size() > asked); // a further page arrived while this was read
  runItems.set(runId, read.items);
  runPages.set(runId, read);
  return read.items;
}

// The page after ``after``, added to what is held. The grid goes on from the run's cursor, a review from its own.
export async function moreOfRun(runId, after = runPages.get(runId)?.next) {
  if (!after) return { items: [], next: null };
  const read = await readRun(runId, PAGE, after);
  const held = runItems.get(runId) || [];
  const have = new Set(held.map(key));
  runItems.set(runId, [...held, ...read.items.filter((item) => !have.has(key(item)))]);
  const waiting = new Set([...(runPages.get(runId)?.waiting || []), ...read.waiting]);
  runPages.set(runId, { next: read.next, totals: read.totals, waiting });
  return { items: read.items, next: read.next };
}

export const firstPage = (runId) => loadRun(runId, PAGE);
export const nextOfRun = (runId) => runPages.get(runId)?.next || null;

// How many entries a run has and how many are to review: the gateway's totals, moved by what this phone has decided
// since. ``more`` says there are pages not read yet.
export function runCounts(runId) {
  const items = runItems.get(runId) || [];
  const page = runPages.get(runId);
  const todo = items.filter(needsReview).length;
  if (!page?.next) return { all: items.length, todo, more: false };
  const counted = items.filter((item) => page.waiting.has(key(item))).length;
  return { all: page.totals.all, todo: page.totals.todo - counted + todo, more: true };
}

// A review that reads on: how many it holds in all, and whether ``index`` is its last.
export const reviewTotal = () => triage.list.length + (triage.next ? triage.rest : 0);
export const isLast = (index) => index >= triage.list.length - 1 && !triage.next;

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
