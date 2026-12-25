// CLIP-REVIEW CR-2: the clip screen. One finished clip, looping and muted, on the decide screen's five zones
// (PHONE-UX-07, the triage's): at least three quarters of the screen; the tray holds the ratings and then the
// Keep-and-then lanes; then Delete, ★, Keep. A plain Keep is one swipe. The ratings ride on the ordinary decision (``clip_review``), so Undo, the outbox and a refusal need
// nothing of their own.
//
// It takes over a clip from the triage (the "item.view" slot) only when the PC says it takes ratings (the lists'
// ``clip_ratings``); otherwise the clip is shown as it always was.

import { bus } from "../../core/bus.js";
import { section } from "../../core/catalog.js";
import { frameClaimed } from "../../core/clipframe.js";
import { forgetRatings, ratingChip, ratingsOf } from "../../core/clipchips.js";
import { categoriesFor, derivesReason, hasSource, wireOf } from "../../core/clipratings.js";
import { el, show, toast } from "../../core/dom.js";
import { buzz } from "../../core/haptic.js";
import { t } from "../../core/labels.js";
import { holdLists, keepMembers } from "../../core/lanefree.js";
import { laneOffered, laneText, membersFor, pickAlbum, reviewLists } from "../../core/lists.js";
import { mediaElement, soundButtonFor } from "../../core/media.js";
import { UNSTAR, decideUndoably, starAfter, starred } from "../../core/outbox.js";
import { canQueue } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { currentTriage } from "../../core/store.js";
import { runName } from "../../core/text.js";
import { frameSheet } from "./frame.js";
import { attachSwipe } from "./swipe.js";

const BY = "triage"; // as the picture screen: a new decision puts the chip row of the one before away
// Row 2 of the design. Frame is not a lane: it is a plain Keep that opens the Frame sheet. Every other lane the PC
// offers a clip is under ⋯ More. Rate is left out: the PC drops a clip from a rating sitting (#683), so a clip placed
// there is never rated.
const FRAME = "frame";
const THEN = ["continue", "again", FRAME, "harvest", "inbox"];
const NEVER = new Set(["rate"]);
const ALBUM = "album";
// The lanes whose chip opens a sheet of the clip's own: when it cannot, the clip is still kept and the toast says why.
const SHEETS = new Set(["continue", "again"]);
// CLIP-REVIEW CR-4: a Delete always offers "✚ Make again instead?" when the PC has an Again lane.
const MAKE_AGAIN = { lane: "again" };

const whyNot = (engines) => {
  if (!canQueue()) return "this phone may not ask the PC to do work";
  return engines && !section("engines")?.body?.engines?.length ? "the PC has not published its clip engines" : "";
};

const clipLanes = (lists) =>
  lists.body.lanes
    .filter((lane) => !lane.hidden && !lane.retired && !lane.system && lane.media.includes("clip"))
    .sort((a, b) => a.order - b.order);

// ``label`` is for a button whose words alone do not say what it does; a lane chip is named by its own words.
const hooked = (hook, node) => ((node.dataset.hook = hook), node); // the tests find the choices by these
const button = (text, label, onclick, className = "") =>
  el("button", { type: "button", class: className, text, ...(label ? { "aria-label": label } : {}), onclick });

export function renderClip({ item, advance, showStatus, chips, showChips, screen }) {
  const { runId } = currentTriage();
  const lists = reviewLists();
  const ratings = ratingsOf(item);
  let ready = false;

  const video = mediaElement(item);
  const [info, ...lines] = slots.render("item.info", { item });
  info?.append(...lines);
  const stage = el("div", { class: "stage" }, [video, info, soundButtonFor(item, video)]);

  // Every decision: the ratings tapped go with it, and a decision is only made once the clip can be seen (or has failed
  // to load: it can still be decided).
  function decide(verdict, favorite, { lane = null, confirmed = false, frame = false } = {}) {
    const now = currentTriage();
    if (!now || now.list[now.index] !== item || Date.now() < now.lockedUntil) return;
    if (!ready) return toast("Still loading");
    const at = video.currentTime; // where Frame was tapped: read before the screen moves on
    const warning = verdict === "delete" && !confirmed && slots.claim("delete.warn", { items: [item] });
    if (warning) return warning.confirm(() => decide(verdict, favorite, { lane, confirmed: true }));
    const hold = holdLists();
    let members = {};
    if (lane) members = membersFor(lists, { verdict: "keep", lane });
    else if (verdict === "keep" && hold) members = keepMembers(hold, item); // a Keep leaves it in the lane it is in
    const review = wireOf(ratings, item);
    if (review) members = { ...members, clip_review: review };
    const given = { ...ratings };
    forgetRatings(item);
    const kept = starAfter(item, verdict, favorite);
    const [held] = decideUndoably([[item, verdict, favorite, [], members]], BY);
    // A bad rating already says why a clip was deleted; with none the reasons are offered, and can be ignored. Either
    // way a Delete can be undone into "Make again" (the existing rescue), when the PC has that lane.
    if (verdict === "delete") {
      const askWhy = !derivesReason(given, item);
      const offer = laneOffered(MAKE_AGAIN.lane, "clip") ? MAKE_AGAIN : null;
      if (askWhy || offer) showChips(item, verdict, favorite, held, lists, null, { offer, askWhy });
    }
    buzz();
    // A disposition that cannot run says why: the clip is kept in its lane all the same.
    const closed = lane && SHEETS.has(lane.id) && !slots.render("item.tools", { item, place: lane.id }).length;
    const unable = closed ? whyNot(true) || "this clip cannot be opened from here" : frame ? whyNot(false) : "";
    const done = favorite === UNSTAR ? t("triage.done_unfavorite") : kept ? t("triage.done_favorite") : verdict === "keep" ? "Kept" : "Deleted";
    const where = lane ? ` · ${laneText(lists, lane, "clip")}` : frame ? " · Frame" : "";
    toast(`${done}${where}${unable ? `. Nothing to open: ${unable}` : ""}`);
    advance();
    if (lane && !closed) bus.emit("item:tools", { item, place: lane.id }); // Continue, Again and Harvest open their sheet for the clip kept
    if (frame && !unable) frameSheet({ item, time: at });
  }

  const star = starred(item);
  const choices = [
    hooked("triage.delete", button("Delete", "Delete", () => decide("delete", false), "delete")),
    hooked("triage.favorite", button(t(star ? "triage.unfavorite_button" : "triage.favorite_button"), t(star ? "triage.unfavorite" : "triage.favorite"), () => decide("keep", star ? UNSTAR : true), "favorite")),
    hooked("clipreview.keep", button("Keep", "Keep", () => decide("keep", false), "keep")),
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
  const otherLanes = lanes.filter((lane) => !THEN.includes(lane.id) && !NEVER.has(lane.id));
  const laneButton = (lane) => {
    if (!lane.actions.includes(ALBUM)) return button(lane.label, "", () => decide("keep", false, { lane: { id: lane.id } }));
    return button(`${lane.label} ▾`, "", () =>
      pickAlbum(lists, (album) => decide("keep", false, { lane: { id: lane.id, ...(album ? { album: album.id ? { id: album.id } : { name: album.name } } : {}) } })),
    );
  };
  // Frame pauses the clip where it is, so "This frame" is the picture on screen when it was tapped.
  const frameButton = () =>
    button("Frame", "", () => {
      video.pause();
      decide("keep", false, { frame: true });
    });
  const thenNodes = THEN.map((id) => {
    if (id === FRAME) return frameClaimed(lists) ? frameButton() : null;
    const lane = lanes.find((entry) => entry.id === id);
    return lane ? laneButton(lane) : null;
  }).filter(Boolean);

  // PHONE-STORYBOARD: first in More, so a Storyboard or another take needs no lane decision.
  info.prepend(...slots.render("item.tools", { item, place: "storyboard" }));
  info.append(
    el("p", { class: "muted", text: hasSource(item) ? "Made from a source picture." : "Not made from a source picture." }),
    el("p", { class: "muted", text: "Keep into another lane:" }),
    el("div", { class: "cr-row cr-more", role: "group", "aria-label": "Other lanes" }, otherLanes.map(laneButton)),
  );

  const tray = [
    el("span", { id: "state", role: "status", hook: "triage.state" }),
    el("div", { class: "cr-row cr-ratings", role: "group", "aria-label": "Rate this clip" }, categoriesFor(item).map((category) => ratingChip(category, ratings))),
    el("div", { class: "cr-row cr-then", role: "group", "aria-label": "Keep and then" }, thenNodes),
  ];
  show(runName(runId), true, screen({ kind: "cr", info, stage, tray, trayKind: "cr-tray", choices, last: [chips()] }));
  showStatus();
}
