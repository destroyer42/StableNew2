// CLIP-REVIEW CR-2: the clip screen. One finished clip, looping and muted, at least three quarters of the height under the
// header; under it two chip rows (ratings, then Keep-and-then lanes) and Delete, ★, Keep at the bottom. A plain Keep is
// one swipe. The ratings ride on the ordinary decision (``clip_review``), so Undo, the outbox and a refusal need
// nothing of their own.
//
// It takes over a clip from the triage (the "item.view" slot) only when the PC says it takes ratings (the lists'
// ``clip_ratings``); otherwise the clip is shown as it always was.

import { bus } from "../../core/bus.js";
import { categoriesFor, chipText, cycle, derivesReason, hasSource, ratingsFrom, wireOf } from "../../core/clipratings.js";
import { el, show, toast } from "../../core/dom.js";
import { holdLists, keepMembers } from "../../core/lanefree.js";
import { laneText, membersFor, pickAlbum, reviewLists } from "../../core/lists.js";
import { mediaElement } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { currentTriage, key } from "../../core/store.js";
import { runName } from "../../core/text.js";
import { attachSwipe } from "./swipe.js";

const BY = "triage"; // as the picture screen: a new decision puts the chip row of the one before away
// Row 2 of the design, the lanes that exist today (Again and Frame are CR-4). Every other lane the PC offers a clip is
// under ⋯ More. Rate is left out: the PC drops a clip from a rating sitting (#683), so a clip placed there is never rated.
const THEN = ["continue", "harvest", "inbox"];
const NEVER = new Set(["rate"]);
const ALBUM = "album";

// The ratings tapped for a clip not decided yet, by item. A decision empties its entry; a screen that finds none reads
// what the clip's decision (a refused one included) carried.
const pending = new Map();

const ratingsOf = (item) => {
  if (!pending.has(key(item))) pending.set(key(item), ratingsFrom(item.decision?.clip_review, item));
  return pending.get(key(item));
};

export const ratingsClaimed = () => reviewLists()?.body.clip_ratings === true;

const clipLanes = (lists) =>
  lists.body.lanes
    .filter((lane) => !lane.hidden && !lane.retired && !lane.system && lane.media.includes("clip"))
    .sort((a, b) => a.order - b.order);

// ``label`` is for a button whose words alone do not say what it does; a lane chip is named by its own words.
const button = (text, label, onclick, className = "") =>
  el("button", { type: "button", class: className, text, ...(label ? { "aria-label": label } : {}), onclick });

// One rating chip: a tap goes round unset, each value, unset.
function ratingChip(category, ratings) {
  const node = el("button", { type: "button", "data-category": category.id });
  const draw = () => {
    node.textContent = chipText(category, ratings[category.id]);
    node.dataset.value = ratings[category.id] ?? "";
    node.setAttribute("aria-pressed", String(ratings[category.id] !== undefined));
  };
  node.addEventListener("click", () => {
    const next = cycle(category, ratings[category.id]);
    if (next === undefined) delete ratings[category.id];
    else ratings[category.id] = next;
    draw();
  });
  draw();
  return node;
}

export function renderClip({ item, step, advance, showStatus, chips, showChips }) {
  const triage = currentTriage();
  const { list, index, runId } = triage;
  const lists = reviewLists();
  const ratings = ratingsOf(item);
  let ready = false;

  const video = mediaElement(item);
  const [info] = slots.render("item.info", { item });
  const stage = el("div", { class: "stage" }, [video, info]);

  // Every decision: the ratings tapped go with it, and a decision is only made once the clip can be seen (or has failed
  // to load: it can still be decided).
  function decide(verdict, favorite, { lane = null, confirmed = false } = {}) {
    const now = currentTriage();
    if (!now || now.list[now.index] !== item || Date.now() < now.lockedUntil) return;
    if (!ready) return toast("Still loading");
    const warning = verdict === "delete" && !confirmed && slots.claim("delete.warn", { items: [item] });
    if (warning) return warning.confirm(() => decide(verdict, favorite, { lane, confirmed: true }));
    const hold = holdLists();
    let members = {};
    if (lane) members = membersFor(lists, { verdict: "keep", lane });
    else if (verdict === "keep" && hold) members = keepMembers(hold, item); // a Keep leaves it in the lane it is in
    const review = wireOf(ratings, item);
    if (review) members = { ...members, clip_review: review };
    const given = { ...ratings };
    pending.delete(key(item));
    const [held] = decideUndoably([[item, verdict, favorite, [], members]], BY);
    // A bad rating already says why a clip was deleted; with none the reasons are offered, and can be ignored.
    if (verdict === "delete" && !derivesReason(given, item)) showChips(item, verdict, favorite, held, lists);
    if (navigator.vibrate) navigator.vibrate(15);
    const done = favorite ? "★ Favorite" : verdict === "keep" ? "Kept" : "Deleted";
    toast(lane ? `${done} · ${laneText(lists, lane, "clip")}` : done);
    advance();
    if (lane) bus.emit("item:tools", { item, place: lane.id }); // Continue and Harvest open their sheet for the clip kept
  }

  const choices = [
    button("Delete", "Delete", () => decide("delete", false), "delete"),
    button("★ Favorite", "Favorite", () => decide("keep", true), "favorite"),
    button("Keep", "Keep", () => decide("keep", false), "keep"),
  ];
  const allow = () => {
    ready = true;
    for (const choice of choices) choice.disabled = false;
  };
  for (const choice of choices) choice.disabled = true;
  video.addEventListener("loadedmetadata", allow, { once: true });
  video.addEventListener("error", allow, { once: true });
  attachSwipe(stage, video, decide);

  const lanes = clipLanes(lists);
  const thenLanes = THEN.map((id) => lanes.find((lane) => lane.id === id)).filter(Boolean);
  const otherLanes = lanes.filter((lane) => !THEN.includes(lane.id) && !NEVER.has(lane.id));
  const laneButton = (lane) => {
    if (!lane.actions.includes(ALBUM)) return button(lane.label, "", () => decide("keep", false, { lane: { id: lane.id } }));
    return button(`${lane.label} ▾`, "", () =>
      pickAlbum(lists, (album) => decide("keep", false, { lane: { id: lane.id, ...(album ? { album: album.id ? { id: album.id } : { name: album.name } } : {}) } })),
    );
  };

  info.append(
    el("p", { class: "muted", text: hasSource(item) ? "Made from a source image." : "Not made from a source image." }),
    el("p", { class: "muted", text: "Keep into another lane:" }),
    el("div", { class: "cr-row cr-more", role: "group", "aria-label": "Other lanes" }, otherLanes.map(laneButton)),
  );

  const previous = button("‹", "Previous item", () => step(-1));
  previous.disabled = index === 0;
  const next = button("›", "Next item", () => step(1));
  next.disabled = index === list.length - 1;

  show(
    runName(runId),
    true,
    el("div", { class: "triage cr" }, [
      el("div", { class: "status" }, [
        el("span", { id: "state", role: "status" }),
        button(`${index + 1} / ${list.length} · ⋯ More`, "More", () => (info.hidden = !info.hidden)),
      ]),
      stage,
      el("div", { class: "chipslot cr-band" }, [
        el("div", { class: "cr-row cr-ratings", role: "group", "aria-label": "Rate this clip" }, categoriesFor(item).map((category) => ratingChip(category, ratings))),
        el("div", { class: "cr-row cr-then", role: "group", "aria-label": "Keep and then" }, thenLanes.map(laneButton)),
        chips(),
      ]),
      el("div", { class: "actions" }, [previous, ...choices, next]),
    ]),
  );
  showStatus();
}
