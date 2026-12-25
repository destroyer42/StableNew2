// The triage stream: one item at a time, swipes, reason tags (or, with the PC's lists, the chip row) and the three
// choices. Owner, 2026-11-29: the picture has at least three quarters of the screen, the item's actions are in their
// workflow's sheet (tools.js) and the choices are near the bottom. PHONE-UX-07: the screen is five zones (zones.js);
// the tray (tray.js) is the item on screen, with a PC's hold its lanes, and the zone under the choices is the chips of
// the decision before it (LANE-FREE).

import { bus } from "../../core/bus.js";
import { el, show, toast } from "../../core/dom.js";
import { wasRefused } from "../../core/groups.js";
import { buzz } from "../../core/haptic.js";
import { swipeStage } from "../../core/itemscreen.js";
import { forgetPlace, notePlace } from "../../core/place.js";
import { closeSheetThen } from "../../core/kit/sheet.js";
import { LABELS, t } from "../../core/labels.js";
import { holdLists, keepMembers, waitsText } from "../../core/lanefree.js";
import { membersFor, refreshLists, reviewLists } from "../../core/lists.js";
import { PREFETCH, mediaElement, mediaUrl, prefetch, soundButtonFor } from "../../core/media.js";
import { UNSTAR, decideUndoably, queueDecision, starAfter, starred } from "../../core/outbox.js";
import { loadScopes } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { currentFilter, currentTriage, firstPage, isLast, key, needsReview, nextOfRun, reviewTotal, runCounts, setTriage } from "../../core/store.js";
import { runName } from "../../core/text.js";
import { AHEAD, awaitMore, keepAhead, readAhead, readTo } from "./ahead.js";
import { chipRow, showChips } from "./chips.js";
import { showSummary } from "./summary.js";
import { toolLine } from "./tools.js";
import { drawLanes, drawReasons, showState, tagRow } from "./tray.js";
import { doubleTaps, openViewer, zoomInPlace } from "../../core/viewer.js";
import { decideScreen } from "./zones.js";

// --- triage -------------------------------------------------------------------------------------------------------

export async function showTriage(runId, libraryId, view) {
  await loadScopes();
  refreshLists(); // REVIEW-LANES: kept for the chips
  const items = await readTo(runId, libraryId, view);
  if (!view.alive()) return;
  const todo = items.filter(needsReview);
  const useTodo = currentFilter() === "todo" && todo.length && (!libraryId || todo.some((i) => i.library_id === libraryId));
  const list = [...(useTodo ? todo : items)];
  if (!list.length) {
    forgetPlace();
    bus.emit("grid:wanted", runId);
    return;
  }
  const index = Math.max(0, list.findIndex((item) => item.library_id === libraryId));
  const counts = runCounts(runId);
  const rest = Math.max(0, useTodo ? counts.todo - todo.length : counts.all - items.length);
  const triage = { runId, list, index, tags: new Set(), lockedUntil: 0, next: nextOfRun(runId), rest, todoOnly: Boolean(useTodo) };
  setTriage(triage);
  if (list.length - index <= AHEAD) await readAhead(triage).catch((error) => console.warn("the next page", error));
  if (view.alive() && currentTriage() === triage) renderItem();
}

export function updateTriageStatus() {
  const node = document.getElementById("state");
  const triage = currentTriage();
  if (!triage || !node) return;
  const item = triage.list[triage.index];
  showState(node, item);
  const line = document.querySelector(".triage .laneline");
  const lists = line && holdLists();
  if (lists) drawLanes(line, lists, item, node, updateTriageStatus);
  if (lists) drawReasons(document.querySelector(".triage .whyline"), lists, item, (reason) => decide("delete", false, false, [reason]));
}

// The swipe is the core's (itemscreen.js); this says when one is not a swipe here.
function attachSwipe(stage, media, item) {
  const zoom = media.tagName === "IMG" ? zoomInPlace(stage, media, item) : null; // PHONE-UX-11
  swipeStage(stage, {
    media,
    items: 1,
    zoomed: () => !!zoom?.zoomed(),
    // The bottom of a video is its scrub bar; dragging there must never decide anything.
    blocked: (event) => (media.tagName === "VIDEO" && event.clientY > media.getBoundingClientRect().bottom - 72) || !!event.target.closest(".info"),
    onDecide: (choice) => decide(choice === "delete" ? "delete" : "keep", choice === "favorite"),
    hook: "triage.swipe-hint",
  });
}

export function renderItem() {
  const triage = currentTriage();
  const { list, index, runId } = triage;
  const item = list[index];
  triage.tags = new Set(item.decision ? item.decision.tags : []);
  keepAhead(triage);
  history.replaceState(null, "", `#/triage/${encodeURIComponent(runId)}/${item.library_id}`);
  notePlace(runId, item.library_id);
  // Another feature may show this item its own way (a compare, a clip); it gets the triage's controls to do it with,
  // the chip row of the decision before it to hold (REVIEW-LANES) and the decide screen's zones (PHONE-UX-07).
  const about = { item, title: runName(runId), index, total: reviewTotal(), atStart: index === 0, atEnd: isLast(index), step, openViewer };
  const screen = (zones) => decideScreen(about, zones);
  const controls = { step, advance, rerender: renderItem, showStatus: updateTriageStatus, doubleTaps, openViewer, chips: chipRow, showChips, screen };
  if (slots.claim("item.view", { item, ...controls })) return;

  const media = mediaElement(item);
  const [info, ...notes] = slots.render("item.info", { item }); // notes: lines other features add to "More info"
  info?.prepend(...slots.render("item.tools", { item, place: "storyboard" }), ...notes); // PHONE-STORYBOARD
  // PHONE-UX-10: the small picture stands in, scaled up, until the large one is in. A background, not a second picture:
  // the stage keeps one image.
  const small = item.kind === "image" ? el("div", { class: "stand-in", "aria-hidden": "true", hook: "triage.small" }) : null;
  if (small) {
    small.style.backgroundImage = `url("${mediaUrl(item, "thumb")}")`;
    media.addEventListener("load", () => small.remove(), { once: true });
  }
  const stage = el("div", { class: "stage" }, [media, small, info, soundButtonFor(item, media)]);
  attachSwipe(stage, media, item);

  // With the PC's lists the reasons come after the decision, on the chip row. Without them they are tags in the tray,
  // chosen before it, with the item's workflows after them.
  const tags = reviewLists() ? null : tagRow();
  const action = (className, text, label, onclick, hook) =>
    el("button", { type: "button", class: className, text, "aria-label": label, onclick, hook });
  const star = starred(item);
  const lanes = !tags && holdLists() ? el("div", { class: "laneline" }) : null;
  const choices = [
    action("delete", t("triage.delete"), t("triage.delete"), () => decide("delete", false), "triage.delete"),
    action("favorite", t(star ? "triage.unfavorite_button" : "triage.favorite_button"), t(star ? "triage.unfavorite" : "triage.favorite"), () => decide("keep", star ? UNSTAR : true), "triage.favorite"),
    action("keep", t("triage.keep"), t("triage.keep"), () => decide("keep", false), "triage.keep"),
  ];
  const current = triage;
  const allow = () => {
    if (currentTriage() !== current || current.list[current.index] !== item) return;
    current.ready = true;
    for (const button of choices) button.disabled = false;
  };
  current.ready = false;
  for (const button of choices) button.disabled = true;
  media.addEventListener(item.kind === "video" ? "loadedmetadata" : "load", allow, { once: true });
  media.addEventListener(
    "error",
    () =>
      stage.append(
        el("div", { class: "info" }, [
          el("p", { text: t("triage.load_failed"), hook: "triage.load-failed" }),
          el("button", { type: "button", class: "primary", text: t("core.try_again"), onclick: renderItem, hook: "triage.retry" }),
          el("button", { type: "button", text: t("triage.decide_unseen"), onclick: allow, hook: "triage.decide-unseen" }),
        ]),
      ),
    { once: true },
  );

  const state = el("span", { id: "state", role: "status", hook: "triage.state" });
  const why = lanes && el("div", { class: "whyline", hidden: "" });
  const tray = [state, ...(tags ? [tags, toolLine(item)] : [why, lanes].filter(Boolean))];
  show(runName(runId), true, screen({ info, stage, tray, choices, last: [chipRow()] }));
  updateTriageStatus();
  prefetch(list.slice(index + 1, index + 1 + PREFETCH));
}

export function step(direction) {
  const triage = currentTriage();
  const index = triage.index + direction;
  if (index >= triage.list.length && triage.next) return awaitMore(triage, () => step(direction));
  if (index < 0 || index >= triage.list.length) return;
  triage.index = index;
  renderItem();
}

// ``reasons``: a Delete by one of the reasons beside the lanes (DELETE-OWN-LANE). ``favorite``: true, false (a star stays) or UNSTAR.
function decide(verdict, favorite, confirmed = false, reasons = []) {
  const triage = currentTriage();
  if (!triage || Date.now() < triage.lockedUntil) return;
  if (!triage.ready) {
    toast(t("triage.still_loading"));
    return;
  }
  const item = triage.list[triage.index];
  const warning = verdict === "delete" && !confirmed && slots.claim("delete.warn", { items: [item] });
  if (warning) return warning.confirm(() => decide(verdict, favorite, true, reasons));
  const lists = reviewLists();
  const tags = lists ? [] : [...triage.tags].filter((tag) => !(verdict === "delete" && tag === "needs_fix"));
  const hold = holdLists();
  const stays = hold && verdict === "keep" ? keepMembers(hold, item) : {}; // LANE-FREE: a Keep leaves it in its lane
  // SR200-8: what may be offered as a reason is settled now. A picture already rated may have had its look revealed by
  // that rating, so it is offered nothing (a lane hold is no rating).
  const rated = ["keep", "delete"].includes(item.decision?.verdict);
  const suggest = lists && verdict === "delete" && !rated ? slots.ask("delete.suggest", { item }).flat() : [];
  const members = reasons.length ? membersFor(lists, { verdict, reasons }) : stays;
  const star = starAfter(item, verdict, favorite);
  const [held] = decideUndoably([[item, verdict, favorite, tags, members]], "triage");
  if (lists) showChips(item, verdict, star, held, lists, stays.lane, { suggest, reasons });
  buzz();
  const done = t(favorite === UNSTAR ? "triage.done_unfavorite" : star ? "triage.done_favorite" : verdict === "keep" ? "triage.done_keep" : "triage.done_delete");
  const waits = stays.lane ? waitsText(hold, stays.lane) : "";
  toast(waits ? `${done} · ${waits}` : done);
  advance();
}

export function advance() {
  // PHONE-UX-11: a decision taken in the info sheet (a clip's other lanes) shuts it before the screen moves on.
  if (document.querySelector("#sheet.info-sheet")) return closeSheetThen(advance);
  const triage = currentTriage();
  if (triage.index + 1 < triage.list.length) {
    triage.index += 1;
    renderItem();
    triage.lockedUntil = Date.now() + 250; // a double tap must not decide the next item unseen
  } else if (triage.next) {
    awaitMore(triage, advance);
  } else {
    showSummary(triage);
  }
}

// An action says what is wrong with the image: switch those reason tags on, and resend a Keep already made for it
// (not one the PC refused: that says nothing, and the picture is still to review).
export function addTags(item, wanted) {
  const triage = currentTriage();
  if (!triage || triage.list[triage.index] !== item) return;
  const before = triage.tags.size;
  for (const tag of wanted) triage.tags.add(tag);
  for (const button of document.querySelectorAll(".tags button[data-tag]")) {
    button.setAttribute("aria-pressed", String(triage.tags.has(button.dataset.tag)));
  }
  const decision = item.decision;
  if (triage.tags.size !== before && decision && decision.verdict === "keep" && !wasRefused(item)) {
    queueDecision(item, "keep", decision.favorite, [...triage.tags], 0, decision); // its reasons and lane stay
    updateTriageStatus();
  }
}

// The sheet of a rework was closed: if its item is still on screen, review moves on.
export function moveOnAfterRework(item) {
  const triage = currentTriage();
  if (triage && key(triage.list[triage.index]) === key(item) && item.state === "rework") advance();
}

// The periodic refresh keeps the item on screen and only brings its rows up to date, so the scroll stays put.
export async function refreshTriage(view) {
  if (!currentTriage()) return false;
  const fresh = await firstPage(currentTriage().runId); // as many as are held
  if (!view.alive() || !currentTriage()) return false;
  const latest = new Map(fresh.map((item) => [key(item), item]));
  for (const item of currentTriage().list) {
    const found = latest.get(key(item));
    if (found) Object.assign(item, found);
  }
  updateTriageStatus();
  return false;
}
