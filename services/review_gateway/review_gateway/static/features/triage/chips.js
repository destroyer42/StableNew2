// REVIEW-LANES 3.1 to 3.4: the chip row for the item just decided. It stays until the next decision, Undo or ×, and
// tapping a chip is optional and never holds up the next swipe. Owner, 2026-11-29: "Two thin rows can be devoted to
// the new chips", and the picture gets three quarters of the screen. The first line says which item and where it went
// (with the workflow's ▸ once its lane is chosen, and ×); the second holds the chips and scrolls sideways. Why? +
// changes what that line shows and adds no line; a Delete's line has room to type a reason before its chips. Choosing
// Rework, Make clip or Continue opens that workflow's sheet (tools.js), where the item's actions now are.
//
// While the decision is still held for Undo, a chip or a letter typed edits that record in place (the same idempotency
// key; nothing more is sent) and the hold starts again, up to 30 s. Afterwards it sends a new decision for the same
// item, which the gateway or the PC takes as replacing the first. So the next swipe never loses what was typed.
//
// SR200-8: a Delete's line may offer what the AI saw as "AI: Hands?". It taps the normal reason's chip, so the two are
// always in step and the record is the same.
//
// LANE-FREE: with a PC that takes a hold, the lanes are chips of the item on screen, so this row is one line about the
// decision before it: its thumbnail, where it went, its reasons (and rescue, which still gives it a lane) and ×.
//
// PHONE-UX-08: on the decide screen the row is the last decision bar (triage.css): thumbnail, the decision as one
// coloured word, the reasons and Undo. A held decision that asks nothing (a lane tap, a clip Keep, a PC without lists)
// still shows there, as a "plain" row that no other place shows.
//
// LANES-I (3.9): a stage group's decision is one record per member (the row's "targets"). Delete reasons after Neither
// go on every member; a lane and Keep reasons go on every kept member; "Why not the other?" puts Delete reasons on the
// members set aside. Rescue after Neither keeps the final in its lane and sets the others aside.

import { bus } from "../../core/bus.js";
import { el, toast } from "../../core/dom.js";
import { LABELS, t } from "../../core/labels.js";
import { choiceNodes, laneText, mediaOf, membersFor, noteLeavingAlbum, reasonsFor, rescueText, reviewLists } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { amendHeld, decideUndoably, orderHeld, QUEUE_KEY, readList } from "../../core/outbox.js";
import { currentTriage } from "../../core/store.js";
import { PLACES, hasTools, openTools } from "./tools.js";

const BY = "chips"; // how this row's own decisions are told apart from the next one
const row = el("div", { class: "chiprow", role: "region", "aria-label": LABELS.triage.last_chips, hidden: "", hook: "triage.chips" });
// { item, lists, media, favorite, lane, state, targets: [{item, key, kept, favorite, pair}] }; state: {verdict,
// reasons, note, lane, why, aside: the Delete reasons of the members set aside}; lane: the chosen lane's id
let shown = null;

// The row's node, for the screen showing the next item to hold. A route that is not review keeps none.
export const chipRow = () => row;

// `held` is the decision's idempotency key, or (a stage group) one target per member's record. CLIP-REVIEW CR-4: `extra`
// is {offer, askWhy, suggest}: a rescue the Delete always has ({lane}), false when the reasons are not to be asked
// again, and the reason ids the AI's look suggests.
export function showChips(item, verdict, favorite, held, lists, lane = null, extra = {}) {
  const targets = Array.isArray(held) ? held : [{ item, key: held, kept: verdict === "keep", favorite, pair: undefined }];
  const aside = { verdict: "delete", reasons: [], note: "", open: false };
  // A Keep again carries why it was kept before (keepMembers): a chip adds to that, it does not replace it.
  const kept = verdict === "keep" ? targets.filter((target) => target.kept).map((target) => target.key) : [];
  const carried = readList(QUEUE_KEY).filter((entry) => kept.includes(entry.idempotency_key));
  const reasons = [...new Set([...(extra.reasons || []), ...carried.flatMap((entry) => entry.reasons || [])])];
  const note = carried.find((entry) => entry.note)?.note || "";
  const state = { verdict, reasons, note, lane, why: false, aside };
  const compact = lists.body.lane_hold === true;
  const { offer = null, askWhy = true, suggest = [] } = extra;
  const media = mediaOf(item);
  shown = { item, lists, media, favorite, state, targets, compact, lane: lane?.id, offer, askWhy, suggest };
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
  if (state.verdict === "delete" && (shown.compact || !shown.askWhy)) return t("triage.deleted");
  if (state.verdict === "delete") return t(clip ? "triage.clip_deleted_why" : "triage.deleted_why");
  return `${favorite ? "★ " : ""}${t(clip ? "triage.clip_kept_to" : "triage.kept_to", { lane: laneText(lists, state.lane, media) })}`;
}

const setAside = () => shown.state.verdict === "keep" && shown.targets.some((target) => !target.kept);

function nodes() {
  const { lists, media, state } = shown;
  const asked = { change: () => send(), noted: () => send(null, { typing: true }) };
  if (setAside() && state.aside.open) {
    const back = el("button", { type: "button", "aria-pressed": "true", text: t("core.back_lanes"), hook: "triage.chips-back", onclick: () => send({ open: false }) });
    return [el("div", { class: "chips" }, [back]), ...choiceNodes(lists, media, state.aside, asked)];
  }
  const found = choiceNodes(lists, media, state, { ...asked, rescue, withLanes: !shown.compact, offer: shown.offer, askWhy: shown.askWhy });
  const offers = state.verdict === "delete" && shown.askWhy ? aiOffers() : null;
  if (offers) found.splice(found.findIndex((node) => node.classList.contains("note-line")), 0, offers);
  if (!setAside() || state.why) return found;
  const others = shown.targets.filter((target) => !target.kept).length;
  const text = t(others > 1 ? "triage.why_not_others" : "triage.why_not_other");
  return [...found, el("div", { class: "chips" }, [el("button", { type: "button", text, hook: "triage.why-not-others", onclick: () => send({ open: true }) })])];
}

// At most two, in the order of the findings, and only reasons the owner's lists offer, under the owner's labels.
function aiOffers() {
  const { lists, media, state, suggest } = shown;
  const offered = reasonsFor(lists, media, "delete");
  const found = suggest.map((id) => offered.find((reason) => reason.id === id)).filter(Boolean).slice(0, 2);
  if (!found.length) return null;
  const buttons = found.map(({ id, label }) =>
    el("button", {
      type: "button",
      class: "ai-offer",
      text: t("triage.ai_offer", { label }),
      hook: "triage.ai-offer",
      "data-offer": id,
      "aria-pressed": String(state.reasons.includes(id)),
      onclick: () => row.querySelector(`[data-chip="${id}"]`).click(),
    }),
  );
  return el("div", { class: "chips", role: "group", "aria-label": t("triage.ai_suggested"), hook: "triage.ai-offers" }, buttons);
}

// The decision in one word and its colour: a lane other than the usual one is what was chosen, so it is the word.
function word() {
  const { lists, media, state, favorite } = shown;
  const { lane } = state;
  const usual = !lane || (lane.id === lists?.body.default_lane?.[media] && !lane.album && !lane.action);
  const [tone, text] =
    state.verdict === "delete"
      ? ["delete", t("triage.deleted")]
      : state.verdict === "keep" && favorite
        ? ["favorite", t("triage.kept_favorite")]
        : lists && !usual
          ? ["lane", laneText(lists, lane, media)]
          : ["keep", t("triage.kept")];
  return el("span", { class: `chiprow-word ${tone}`, title: text, text, hook: "triage.last-word" });
}

const thumb = (item) => el("img", { src: mediaUrl(item, "thumb"), alt: "", hook: "triage.last-thumb" });

// A decision just held that may get no reasons: said from its own records, until showChips says more.
function showHeld(keys) {
  const entries = readList(QUEUE_KEY).filter((entry) => keys.includes(entry.idempotency_key));
  const triage = currentTriage();
  if (!entries.length || !triage || !document.querySelector(".triage")) return hideChips();
  const entry = entries.findLast((one) => one.verdict !== "delete") || entries.at(-1);
  shown = {
    plain: true,
    item: entry,
    lists: reviewLists(),
    media: mediaOf(triage.list[triage.index]),
    favorite: entry.favorite,
    state: { verdict: entry.verdict === "delete" ? "delete" : "keep", lane: entry.lane },
    targets: keys.map((key) => ({ key })),
  };
  draw();
}

function draw() {
  if (!shown) return;
  const { state } = shown;
  if (shown.plain) {
    row.className = "chiprow plain";
    row.replaceChildren(thumb(shown.item), word());
    row.hidden = false;
    return;
  }
  row.className = `chiprow ${state.verdict}${shown.compact ? " one" : ""}`;
  const title = heading();
  const item = pictured();
  const place = state.verdict === "keep" && state.lane && hasTools(item, state.lane.id) ? state.lane.id : null;
  const head = [
    thumb(item),
    el("span", { class: "chiprow-title", title, text: title, hook: "triage.chips-title" }),
    word(),
  ];
  const tail = [
    place ? el("button", { type: "button", class: "chiprow-open", hook: "triage.chips-tools", text: PLACES[place].open, onclick: () => openTools(item, place) }) : null,
    el("button", { type: "button", class: "chiprow-close", text: "×", "aria-label": t("triage.close_chips"), onclick: hideChips, hook: "triage.chips-close" }),
  ].filter(Boolean);
  const chips = el("div", { class: "chipline" }, nodes());
  row.replaceChildren(...(shown.compact ? [...head, chips, ...tail] : [el("div", { class: "chiprow-head" }, [...head, ...tail]), chips]));
  row.hidden = false;
}

// The item the row is about: the (first) kept member, else the final.
const pictured = () => (shown.targets.find((target) => target.kept && shown.state.verdict === "keep") || shown.targets.at(-1)).item;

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

// The records now say what the chips say: edited while held, else decided again (Keeps first, as LANES-H wants). A lane
// with a workflow, just chosen, opens its sheet; a rescue only parks the item there (owner decision D3). While the
// owner is typing the row is left as it is.
function send(asideChange = null, { parking = false, typing = false } = {}) {
  if (asideChange) Object.assign(shown.state.aside, asideChange);
  const before = shown.lane;
  const { targets } = shown;
  let records = targets.map(recordFor);
  const amended = records.map((record, i) => amendHeld(targets[i].key, record));
  const rank = (i) => (records[i].verdict === "keep" ? 0 : 1);
  const order = targets.map((target, i) => i).sort((a, b) => rank(a) - rank(b));
  if (amended.every(Boolean)) {
    orderHeld(order.map((i) => targets[i].key)); // a rescue made the final a Keep: it goes first
    shown.targets = order.map((i) => targets[i]);
  } else {
    // The record before is on its way with its note, so a note cleared since then is said to be.
    for (const words of [shown.state, shown.state.aside]) words.had = words.sent ?? words.had;
    records = targets.map(recordFor);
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
  for (const words of [shown.state, shown.state.aside]) words.sent = words.note.trim();
  shown.lane = shown.state.verdict === "keep" ? shown.state.lane?.id : undefined;
  if (typing) return;
  const rescued = () => row.querySelector(".rescue")?.textContent;
  const [offered, at] = [rescued(), row.querySelector(".chipline").scrollLeft];
  draw();
  // A Delete's row stays where it was, with the reason just tapped in view, unless it has a new rescue at its front.
  if (shown.state.verdict === "delete" && rescued() === offered) row.querySelector(".chipline").scrollLeft = at;
  if (!parking && shown.lane && shown.lane !== before) openTools(pictured(), shown.lane);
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
  send(null, { parking: true });
  toast(t("triage.kept_for", { what: rescueText(shown.lists, found) }));
}

// A review screen keeps the row (a run's grid after its last item, say); any other screen has none.
const REVIEW = /^#\/?$|^#\/(run|section|triage)\//;

export function startChips() {
  bus.on("decision:held", (keys, by) => by !== BY && showHeld(keys));
  bus.on("decision:undone", (keys) => shown && shown.targets.some((target) => keys.includes(target.key)) && hideChips());
  bus.on("route:start", () => {
    if (!shown) return;
    if (!REVIEW.test(location.hash || "#/")) return hideChips();
    document.body.append(row); // floats over the next screen until a triage takes it in again
  });
}
