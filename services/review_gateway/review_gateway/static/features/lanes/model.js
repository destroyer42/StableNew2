// REVIEW-LANES 3.5 and 3.8: the lanes as this phone knows them. That is the PC's last "lanes" section (and the pages
// of a lane being looked at), with this phone's own moves laid over it until the PC's next copy shows them. A lane is
// never a queue: what is listed here is the PC's projection of each item's current decision, and a move is a new
// decision through the outbox.

import { actionLabel, refreshSection, section } from "../../core/catalog.js";
import { DELETED } from "../../core/lanefree.js";
import { t } from "../../core/labels.js";
import { reviewLists } from "../../core/lists.js";
import { QUEUE_KEY, REJECTED_KEY, isRequest, readList } from "../../core/outbox.js";
import { canQueue } from "../../core/session.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { findItem, key } from "../../core/store.js";

export const DONE = "done"; // the system lane Mark done moves an item to
const MOVES_KEY = "rg.lane-moves"; // moves this phone made that the PC's copy does not show yet
const MOVE_FOR_MS = 15 * 60 * 1000; // after this the PC's copy is believed, whatever it says
const MOVES_MAX = 500;

const byOrder = (a, b) => a.order - b.order;
const shownLane = (lane) => !lane.hidden && !lane.retired;
const defaultLane = (lists, media) => lists.body.default_lane?.[media] || "gallery";

// The section's pages of a lane after the first: "lanes/{id}/{page}", 2 up to the overview's "pages".
const pageNames = (lane) => Array.from({ length: Math.max(0, (lane.pages || 1) - 1) }, (_, at) => `lanes/${lane.id}/${at + 2}`);

// Asks the gateway for the overview again (and a lane's own pages when ``laneId`` names one); nothing waits for it
// unless the caller does. Sections need the queue grant.
export async function refreshLanes(maxAgeMs = 60000, laneId = "") {
  if (!canQueue()) return;
  await refreshSection("lanes", maxAgeMs);
  const lane = section("lanes")?.body?.lanes?.find((entry) => entry.id === laneId);
  if (lane) await Promise.all(pageNames(lane).map((name) => refreshSection(name, maxAgeMs)));
}

// One phone item for a listed one: what the screens, the outbox and the action row need.
function itemOf(listed, lane, mark = "") {
  return {
    library_id: listed.library_id,
    sha256: listed.sha256,
    media: listed.media,
    kind: listed.media === "clip" ? "video" : "image",
    variants: [],
    lane,
    action: listed.action || "",
    reasons: listed.reasons || [],
    note: listed.note || "",
    album: listed.album || "",
    unavailable: listed.unavailable || null, // {family, actions}: what this picture's model cannot rework
    since: listed.since || "",
    rework_ended: listed.rework_ended || null, // {outcome, reason?}
    held: Boolean(listed.held), // LANE-FREE: in the lane, not decided
    favorite: Boolean(listed.favorite),
    laneState: lane === DONE ? "done" : listed.state || "waiting",
    mark, // "unsent": still on this phone; "sent": the PC's copy does not show it yet
  };
}

// REWORK-FAILED-STUCK: why an undecided item's last rework brought nothing back ("" when none ended that way).
export function endedText({ rework_ended: ended }) {
  if (!ended) return "";
  if (ended.outcome === "cancelled") return t("lanes.rework_cancelled");
  return ended.reason ? t("lanes.rework_failed_why", { reason: ended.reason }) : t("lanes.rework_failed");
}

// The action a lane suggests for an item: its own, else the lane's one phone action (Make video, Continue clip).
export function suggestion(lane, item) {
  const own = item.action && item.action !== "desk" ? item.action : "";
  const only = lane.actions.length === 1 && actionLabel(lane.actions[0]) ? lane.actions[0] : "";
  return own || only;
}

// --- this phone's moves ---------------------------------------------------------------------------------------------
// A move is remembered from the outbox while it waits there, and kept once sent, until the PC's copy shows it.

const readMoves = () => readSetting(MOVES_KEY, []).filter((move) => Date.now() - move.at < MOVE_FOR_MS);

function moveOf(entry, listed, lists) {
  const media = listed?.media || (findItem(key(entry))[0]?.kind === "video" ? "clip" : "image");
  const stays = entry.verdict === "keep" || entry.verdict === "hold";
  const kept = lists.body.lanes.some((lane) => lane.id === DELETED) ? DELETED : ""; // an older PC lists no deleted item
  const to = stays ? entry.lane?.id || defaultLane(lists, media) : kept;
  return {
    idempotency_key: entry.idempotency_key,
    library_id: entry.library_id,
    sha256: entry.sha256,
    media,
    from: listed?.lane || "",
    to,
    held: entry.verdict === "hold",
    favorite: entry.verdict === "keep" && Boolean(entry.favorite),
    action: entry.lane?.action || "",
    reasons: entry.reasons || (stays && listed?.lane !== DELETED && listed?.reasons) || [],
    note: stays ? "" : (entry.note ?? listed?.note ?? ""),
    unavailable: listed?.unavailable,
    at: Date.now(),
  };
}

// Whether the PC's copy of a deleted item says what this phone's Delete said.
const sameWords = (now, move) => now.note === (move.note || "") && [...now.reasons].sort().join() === [...move.reasons].sort().join();

// Remembers the decisions in the outbox that move a listed item, or that name a lane.
export function noteMoves(listed = listedItems()) {
  const lists = reviewLists();
  if (!lists) return;
  const moves = readMoves();
  const known = new Map(moves.map((move) => [move.idempotency_key, move]));
  for (const entry of readList(QUEUE_KEY).filter((e) => !isRequest(e))) {
    const found = listed.get(key(entry));
    if (!found && !entry.lane) continue;
    const before = known.get(entry.idempotency_key);
    known.set(entry.idempotency_key, { ...moveOf(entry, found || (before && { ...before, lane: before.from }), lists), at: before?.at || Date.now() });
  }
  const refused = new Set(readList(REJECTED_KEY).map((entry) => entry.idempotency_key));
  writeSetting(MOVES_KEY, [...known.values()].filter((move) => !refused.has(move.idempotency_key)).slice(-MOVES_MAX));
}

// Undo took these decisions back: they move nothing.
export function forgetMoves(keys) {
  writeSetting(MOVES_KEY, readMoves().filter((move) => !keys.includes(move.idempotency_key)));
}

// --- the model ------------------------------------------------------------------------------------------------------

function listedItems() {
  const listed = new Map();
  for (const lane of section("lanes")?.body?.lanes || []) {
    const pages = pageNames(lane).map((name) => section(name)?.body).filter((body) => body?.lane === lane.id);
    for (const entry of [...lane.items, ...pages.flatMap((body) => body.items)]) listed.set(key(entry), { ...entry, lane: lane.id });
  }
  return listed;
}

// {lists, lanes: [{id, label, media, actions, count, waiting, started, done, away, items}], unsent, sent} or null
// while the PC has published no lanes (an older PC, or a phone without the queue grant): then nothing is shown.
export function laneModel() {
  const lists = reviewLists();
  const overview = section("lanes")?.body;
  if (!lists || !Array.isArray(overview?.lanes)) return null;
  const listed = listedItems();
  noteMoves(listed);
  const counted = new Map(overview.lanes.map((lane) => [lane.id, lane]));
  const lanes = lists.body.lanes.filter(shownLane).sort(byOrder).map((entry) => {
    const found = counted.get(entry.id) || { count: 0, waiting: 0, started: 0, done_7d: 0 };
    const away = overview.not_on_phone?.[entry.id] || 0;
    const label = entry.system ? entry.label || "Finished" : entry.label;
    return { ...entry, label, count: found.count, waiting: found.waiting, started: found.started, done: found.done_7d, away, items: [] };
  });
  const laneOf = new Map(lanes.map((lane) => [lane.id, lane]));
  const items = new Map([...listed].map(([found, entry]) => [found, itemOf(entry, entry.lane)]));
  const waiting = new Set(readList(QUEUE_KEY).map((entry) => entry.idempotency_key));
  let unsent = 0;
  let sent = 0;
  for (const move of readMoves()) {
    const at = key(move);
    const now = items.get(at);
    const shown = move.to ? now?.lane === move.to && now.held === Boolean(move.held) && !now.mark && (move.to !== DELETED || sameWords(now, move)) : !now;
    if (shown && !waiting.has(move.idempotency_key)) continue; // the PC's copy has it: the move is done with
    const mark = waiting.has(move.idempotency_key) ? "unsent" : "sent";
    if (mark === "unsent") unsent += 1;
    else sent += 1;
    shift(laneOf.get(now ? now.lane : move.from), now?.laneState || "waiting", -1);
    items.delete(at);
    if (!move.to) continue;
    const moved = itemOf({ ...move, state: "waiting" }, move.to, mark);
    items.set(at, moved);
    shift(laneOf.get(move.to), moved.laneState, 1);
  }
  for (const item of items.values()) laneOf.get(item.lane)?.items.push(item);
  return { lists, lanes, unsent, sent };
}

function shift(lane, state, by) {
  if (!lane) return;
  if (state === "done") lane.done = Math.max(0, lane.done + by);
  else {
    lane[state] = Math.max(0, lane[state] + by);
    lane.count = Math.max(0, lane.count + by);
  }
}
