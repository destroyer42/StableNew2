// The triage stream: one item at a time, swipes, reason tags (or, with the PC's lists, the chip row) and the three
// choices. Owner, 2026-11-29: the picture has at least three quarters of the screen under the header; the band under
// it is two thin lines, the item's actions are in their workflow's sheet (tools.js), and the choices are at the bottom.
// LANE-FREE: with a PC that takes a hold, the band's first line is the lanes of the item on screen, decided or not, and
// its second the chips of the decision before it.

import { bus } from "../../core/bus.js";
import { el, show, toast } from "../../core/dom.js";
import { groupDecided, isStageGroup, memberHeld, membersOf } from "../../core/groups.js";
import { LABELS, t } from "../../core/labels.js";
import { chooseLane, holdLists, keepMembers, standing, waitsText } from "../../core/lanefree.js";
import { TAGS, laneChips, laneText, mediaOf, refreshLists, reviewLists } from "../../core/lists.js";
import { PREFETCH, mediaElement, prefetch } from "../../core/media.js";
import { NOT_SAVED, decideUndoably, queueDecision } from "../../core/outbox.js";
import { leaving } from "../../core/router.js";
import { loadScopes } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { currentFilter, currentTriage, firstPage, isLast, key, needsReview, nextOfRun, reviewTotal, runCounts, setTriage } from "../../core/store.js";
import { REASONS, isStream, runName } from "../../core/text.js";
import { AHEAD, awaitMore, keepAhead, readAhead, readTo } from "./ahead.js";
import { chipRow, showChips } from "./chips.js";
import { PLACES, hasTools, openTools, toolLine } from "./tools.js";
import { doubleTaps, openViewer } from "./viewer.js";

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

// "In Rework · not decided", and what became of the record; a hold that was not taken says why.
function heldText(member) {
  if (member.state === "refused" || member.state === "rejected") return `${t("triage.lane")}${progress(member)}`;
  const lists = reviewLists();
  const where = lists && member.decision.lane ? laneText(lists, member.decision.lane, mediaOf(member)) : t("triage.a_lane");
  return `${t("triage.in_lane", { where })}${member.state === "applied" ? "" : progress(member)}`;
}

function statusText(item) {
  const held = membersOf(item).find(memberHeld);
  if (held) return heldText(held);
  if (item.state === "rework") return t("triage.sent_for_rework");
  if (isStageGroup(item)) {
    // LANES-I: a job's stage versions; the line says what the group decision kept, and the final's progress.
    const decided = groupDecided(item);
    if (!decided) return t("triage.which_to_keep"); // short: the status line stays one thin line on a small phone
    return `${decided}${progress(item)}`;
  }
  if (!item.decision) {
    if (item.original_missing) return t("triage.no_original");
    if (!item.compare) return t("triage.not_decided");
    return t(item.compare.desk ? "triage.reprocess_result" : "triage.rework_result");
  }
  if (item.decision.verdict === "hold") return heldText(item);
  const choice = LABELS.triage[item.decision.favorite ? "favorite" : item.decision.verdict === "keep" ? "keep" : "delete"];
  return `${choice}${progress(item)}`;
}

function progress(item) {
  if (item.state === "unsent") return t("triage.sending");
  if (item.state === "pending") return t("triage.waiting");
  if (item.state === "refused") return t("triage.refused", { reason: REASONS[item.reason_code] || t("triage.no_reason") });
  if (item.state === "rejected") return t("triage.not_saved", { reason: NOT_SAVED[item.reason_code] || t("triage.not_accepted") });
  return t("triage.applied");
}

export function updateTriageStatus() {
  const node = document.getElementById("state");
  const triage = currentTriage();
  if (!triage || !node) return;
  const item = triage.list[triage.index];
  node.textContent = statusText(item) + slots.render("item.status", { item }).join("");
  node.className = item.state === "refused" || item.state === "rejected" ? "refused" : "";
  const line = document.querySelector(".triage .laneline");
  const lists = line && holdLists();
  if (lists) drawLanes(line, lists, item);
}

// LANE-FREE: the lanes of the item on screen. Choosing one stays on the item; its workflow's ▸ (first, so it is in
// sight) opens what that lane can do. A deleted item has no lane to give.
function drawLanes(line, lists, item) {
  const now = standing(lists, item);
  const front = slots.render("lane.front", { item }); // AI-LOOK's chip
  if (now.verdict === "delete") {
    line.replaceChildren(...front, el("span", { class: "muted", text: t("triage.deleted_no_lane"), hook: "triage.deleted-note" }));
    return;
  }
  const current = now.lane?.id;
  const left = line.scrollLeft;
  const tools =
    current && hasTools(item, current)
      ? el("button", { type: "button", class: "chiprow-open", hook: "triage.lane-tools", text: PLACES[current].open, onclick: () => openTools(item, current) })
      : null;
  const pick = (lane) => {
    const triage = currentTriage();
    if (!triage || triage.list[triage.index] !== item || Date.now() < triage.lockedUntil) return;
    if (!triage.ready) return toast(t("triage.still_loading"));
    if (lane.id === current && !lane.album && hasTools(item, current)) return openTools(item, current);
    if (!chooseLane(item, lane)) return;
    updateTriageStatus();
    openTools(item, lane.id);
  };
  line.replaceChildren(...[...front, tools, laneChips(lists, mediaOf(item), current, pick)].filter(Boolean));
  line.scrollLeft = left;
}

function attachSwipe(stage, media, info, item) {
  const taps = doubleTaps();
  const hint = el("div", { class: "hint", hidden: "", hook: "triage.swipe-hint" });
  stage.append(hint);
  let start = null;
  let pointers = 0;
  const choose = (dx, dy) => {
    if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.3) return dx > 0 ? "keep" : "delete";
    if (dy < -90 && Math.abs(dy) > Math.abs(dx) * 1.3) return "favorite";
    return null;
  };
  const reset = () => {
    start = null;
    media.style.transform = "";
    hint.hidden = true;
  };
  stage.addEventListener("pointerdown", (event) => {
    pointers += 1;
    const zoomed = window.visualViewport && window.visualViewport.scale > 1.05;
    // The bottom of a video is its scrub bar; dragging there must never decide anything.
    const scrubbing = media.tagName === "VIDEO" && event.clientY > media.getBoundingClientRect().bottom - 72;
    if (pointers > 1 || zoomed || scrubbing || event.target.closest(".info")) return reset();
    start = { x: event.clientX, y: event.clientY };
  });
  stage.addEventListener("pointermove", (event) => {
    if (!start) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    media.style.transform = `translate(${dx}px, ${Math.min(dy, 0)}px)`;
    const choice = choose(dx, dy);
    hint.hidden = !choice;
    if (choice) {
      hint.className = `hint ${choice}`;
      hint.textContent = LABELS.triage.swipe[choice];
    }
  });
  stage.addEventListener("pointerup", (event) => {
    pointers = Math.max(0, pointers - 1);
    if (!start) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    const choice = choose(dx, dy);
    reset();
    if (choice) decide(choice === "delete" ? "delete" : "keep", choice === "favorite");
    else if (Math.abs(dx) < 8 && Math.abs(dy) < 8 && media.tagName === "IMG") {
      taps(event.clientX, event.clientY, () => (info.hidden = !info.hidden), () => openViewer(item));
    }
  });
  stage.addEventListener("pointercancel", () => {
    pointers = Math.max(0, pointers - 1);
    reset();
  });
}

export function renderItem() {
  const triage = currentTriage();
  const { list, index, runId } = triage;
  const item = list[index];
  triage.tags = new Set(item.decision ? item.decision.tags : []);
  keepAhead(triage);
  history.replaceState(null, "", `#/triage/${encodeURIComponent(runId)}/${item.library_id}`);
  // Another feature may show this item its own way (a compare); it gets the triage's controls to do it with, and the
  // chip row of the decision before it to hold (REVIEW-LANES).
  const controls = { step, advance, rerender: renderItem, showStatus: updateTriageStatus, doubleTaps, openViewer, chips: chipRow, showChips };
  if (slots.claim("item.view", { item, ...controls })) return;

  const media = mediaElement(item);
  const [info, ...notes] = slots.render("item.info", { item }); // notes: lines other features add to "More info"
  info?.prepend(...slots.render("item.tools", { item, place: "storyboard" }), ...notes); // PHONE-STORYBOARD
  const stage = el("div", { class: "stage" }, [media, info]);
  attachSwipe(stage, media, info, item);

  // The band under the picture keeps its two lines whatever it holds, so the picture never changes size. With the PC's
  // lists the reasons come after the decision, on the chip row. Without them, these tags come first, on one line, and
  // the second line opens the item's workflows.
  const tags = reviewLists() ? null : el(
    "div",
    { class: "tags", role: "group", "aria-label": t("core.reason_tags"), hook: "triage.tags" },
    TAGS.map(([value, text]) => {
      const button = el("button", {
        type: "button",
        text,
        "data-tag": value,
        hook: `triage.tag-${value}`,
        "aria-pressed": String(triage.tags.has(value)),
      });
      button.addEventListener("click", () => {
        const { tags } = currentTriage();
        if (!tags.delete(value)) tags.add(value);
        button.setAttribute("aria-pressed", String(tags.has(value)));
      });
      return button;
    }),
  );
  const action = (className, text, label, onclick, hook) =>
    el("button", { type: "button", class: className, text, "aria-label": label, onclick, hook });
  const lanes = !tags && holdLists() ? el("div", { class: "laneline" }) : null;
  const choices = [
    action("delete", t("triage.delete"), t("triage.delete"), () => decide("delete", false), "triage.delete"),
    action("favorite", t("triage.favorite_button"), t("triage.favorite"), () => decide("keep", true), "triage.favorite"),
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

  const previous = action("", "‹", t("triage.previous_item"), () => step(-1), "triage.previous");
  previous.disabled = index === 0;
  const next = action("", "›", t("triage.next_item"), () => step(1), "triage.next");
  next.disabled = isLast(index);

  show(
    runName(runId),
    true,
    el("div", { class: "triage" }, [
      el("div", { class: "status" }, [
        el("span", { id: "state", role: "status", hook: "triage.state" }),
        el("button", { type: "button", text: t("triage.more_info", { n: index + 1, total: reviewTotal() }), hook: "triage.position", onclick: () => (info.hidden = !info.hidden) }),
      ]),
      stage,
      el("div", { class: "chipslot" }, tags ? [tags, toolLine(item)] : [lanes, chipRow()].filter(Boolean)),
      el("div", { class: "actions" }, [
        previous,
        ...choices,
        next,
      ]),
    ]),
  );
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

function decide(verdict, favorite, confirmed = false) {
  const triage = currentTriage();
  if (!triage || Date.now() < triage.lockedUntil) return;
  if (!triage.ready) {
    toast(t("triage.still_loading"));
    return;
  }
  const item = triage.list[triage.index];
  const warning = verdict === "delete" && !confirmed && slots.claim("delete.warn", { items: [item] });
  if (warning) return warning.confirm(() => decide(verdict, favorite, true));
  const lists = reviewLists();
  const tags = lists ? [] : [...triage.tags].filter((tag) => !(verdict === "delete" && tag === "needs_fix"));
  const hold = holdLists();
  const stays = hold && verdict === "keep" ? keepMembers(hold, item) : {}; // LANE-FREE: a Keep leaves it in its lane
  // SR200-8: what may be offered as a reason is settled now. A picture already rated may have had its look revealed by
  // that rating, so it is offered nothing (a lane hold is no rating).
  const rated = ["keep", "delete"].includes(item.decision?.verdict);
  const suggest = lists && verdict === "delete" && !rated ? slots.ask("delete.suggest", { item }).flat() : [];
  const [held] = decideUndoably([[item, verdict, favorite, tags, stays]], "triage");
  if (lists) showChips(item, verdict, favorite, held, lists, stays.lane, { suggest });
  if (navigator.vibrate) navigator.vibrate(15);
  const done = t(favorite ? "triage.done_favorite" : verdict === "keep" ? "triage.done_keep" : "triage.done_delete");
  const waits = stays.lane ? waitsText(hold, stays.lane) : "";
  toast(waits ? `${done} · ${waits}` : done);
  advance();
}

export function advance() {
  const triage = currentTriage();
  if (triage.index + 1 < triage.list.length) {
    triage.index += 1;
    renderItem();
    triage.lockedUntil = Date.now() + 250; // a double tap must not decide the next item unseen
  } else if (triage.next) {
    awaitMore(triage, advance);
  } else {
    toast(t(isStream(triage.runId) ? "triage.nothing_more" : "triage.end_of_run"));
    location.hash = leaving(triage.runId);
  }
}

// An action says what is wrong with the image: switch those reason tags on, and resend a Keep already made for it.
export function addTags(item, wanted) {
  const triage = currentTriage();
  if (!triage || triage.list[triage.index] !== item) return;
  const before = triage.tags.size;
  for (const tag of wanted) triage.tags.add(tag);
  for (const button of document.querySelectorAll(".tags button[data-tag]")) {
    button.setAttribute("aria-pressed", String(triage.tags.has(button.dataset.tag)));
  }
  const decision = item.decision;
  if (triage.tags.size !== before && decision && decision.verdict === "keep") {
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
