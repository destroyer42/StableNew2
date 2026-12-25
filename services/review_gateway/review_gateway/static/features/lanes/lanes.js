// REVIEW-LANES 3.5: the Lanes screen and one lane's Waiting, Started and Finished lists,
// with select mode for Move to…, Mark done and Delete on many items at once.

import { bus } from "../../core/bus.js";
import { actionLabel } from "../../core/catalog.js";
import { el, show, toast } from "../../core/dom.js";
import { mediaUrl } from "../../core/media.js";
import { begin, chosenCount, doButton, isChosen, narrow, pressable, selecting, selectTools, stepButton, stop } from "../../core/select.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { key } from "../../core/store.js";
import { gallery, noMatch, thumbUrl, typed, viewBar, viewState } from "../../core/view.js";
import { deletedGroups, deletedInOrder, forgetOrder, isDeleted, restore } from "./deleted.js";
import { fixAll, fixable, rateThese, ratableIn } from "./fix.js";
import { decideMany, deleteSheet, moveSheet } from "./item.js";
import { DONE, endedText, laneModel, refreshLanes, suggestion } from "./model.js";

const MAX_AT_ONCE = 500; // the selection's bound, as for a run's grid (design 3.3)
let drawn = null; // what redraws the lanes screen on show, when a move or a new copy of the section changes it
const unfolded = new Set(); // lanes whose Finished list is open: the screen is drawn again on every tap and refresh
const scope = (lane) => `lanes:${lane.id}`; // a lane's list in select mode (core/select.js; PHONE-BATCH PB-1)

export function leaveLanes() {
  drawn = null; // a selection ends with its screen
}

// Drawn again where it stands, so the list does not jump.
export function redraw() {
  if (!drawn) return;
  const y = window.scrollY;
  drawn();
  window.scrollTo(0, y);
}

const countText = (lane) => (lane.system && !isDeleted(lane) ? lane.done : lane.count);
const open = (hash) => () => (location.hash = hash);
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function unsentLine(model) {
  const parts = [model.unsent ? `${plural(model.unsent, "move")} not yet sent` : "", model.sent ? `${plural(model.sent, "move")} sent` : ""];
  const text = parts.filter(Boolean).join(" · ");
  return text ? el("p", { class: "lane-unsent", role: "status", text }) : null;
}

// --- the Lanes screen -----------------------------------------------------------------------------------------------

function laneRow(lane) {
  const parts = isDeleted(lane)
    ? [t("lanes.deleted_n", { n: lane.count })]
    : lane.system
    ? [`${lane.done} this week`]
    : [`${lane.waiting} waiting`, `${lane.started} started`, `${lane.done} finished this week`];
  return el("button", { type: "button", class: "lane-row", "data-anchor": lane.id, "data-lane": lane.id, onclick: open(`#/lanes/${lane.id}`) }, [
    el("span", { class: "lane-name", text: lane.label }),
    el("span", { class: "chip todo", text: String(countText(lane)) }),
    el("span", { class: "lane-detail muted", text: [...parts, lane.away ? `${lane.away} on the desk only` : ""].filter(Boolean).join(" · ") }),
  ]);
}

export async function showLanes(view, again = false) {
  await refreshLanes(again ? 15000 : 0);
  if (!view.alive()) return;
  drawn = () => {
    const model = laneModel();
    if (!model) return show("Lanes", false, el("p", { class: "muted", text: "The PC has not published its lanes yet." }));
    show("Lanes", false, unsentLine(model), ...model.lanes.map(laneRow)); // a tab's own screen
  };
  drawn();
}

// --- one lane -------------------------------------------------------------------------------------------------------

const reasonText = (lists, id) => lists.body.reasons.find((reason) => reason.id === id)?.label || id;

function itemText(model, lane, item, here) {
  const what = item.reasons.map((id) => reasonText(model.lists, id));
  const desk = here ? "" : "on the desk"; // ``here``: the phone can do what this lane is for
  const doing = item.action === "desk" ? desk : item.action ? actionLabel(item.action) || item.action : item.album;
  const state = item.mark === "unsent" ? "not yet sent" : item.mark === "sent" ? "sent" : item.laneState === "started" ? "started" : "";
  const held = item.held ? "not decided" : "";
  return [what.join(", "), item.note, doing, held, endedText(item), state].filter(Boolean).join(" · ") || (item.media === "clip" ? "Clip" : "Picture");
}

// PHONE-MOTION: a clip in the Harvest lane is harvested from its row, where the PC takes that.
const harvestOf = (lane, item) => (lane.id === "harvest" && item.laneState !== "done" ? slots.render("item.tools", { item, place: "harvest" })[0] : null);

function itemRow(model, lane, item) {
  // Every picture in Rework has Fix ▸ (its whole sheet); the other lanes ask their one suggested action.
  const reworkable = lane.id === "rework" && item.media === "image" && item.laneState !== "done";
  const action = !reworkable && item.laneState === "waiting" ? suggestion(lane, item) : "";
  const harvest = harvestOf(lane, item);
  harvest?.classList.add("lane-fix");
  const fix = reworkable || action
    ? el("button", {
        type: "button",
        class: "lane-fix",
        text: reworkable ? "Fix ▸" : `${actionLabel(action)} ▸`,
        onclick: (event) => {
          event.stopPropagation();
          if (reworkable) bus.emit("item:tools", { item, place: "rework" });
          else bus.emit("item:suggest", { item, action, open: true });
        },
      })
    : harvest;
  const choosing = selecting(scope(lane));
  const chosen = choosing && isChosen(key(item));
  const node = el(
    "div",
    { class: `lane-item${chosen ? " selected" : ""}${item.mark ? " moved" : ""}`, role: "button", tabindex: "0", "data-anchor": item.library_id, ...(choosing ? { "aria-pressed": String(Boolean(chosen)) } : {}) },
    [
      el("img", { src: mediaUrl(item, "thumb"), loading: "lazy", decoding: "async", alt: "" }),
      el("span", { class: "lane-item-text", text: itemText(model, lane, item, Boolean(harvest)) }),
      choosing ? null : fix,
    ],
  );
  // A long press starts selecting, as in a run's grid; a press that begins on the row's own button is that button's.
  const open = () => (location.hash = `#/lanes/${lane.id}/${encodeURIComponent(item.library_id)}`);
  pressable(node, { scope: scope(lane), key: key(item), open, redraw, skip: (target) => Boolean(target.closest?.("button")) });
  return node;
}

// GALLERY-VIEW: the Grid view of an item. It has no Fix / Make video / Continue button of its own (that is the item
// screen's, and the List view's); the row's text is its accessible name, a clip has the play badge and a moved item its mark.
function itemTile(model, lane, item, view) {
  const choosing = selecting(scope(lane));
  const chosen = choosing && isChosen(key(item));
  const clip = item.media === "clip";
  const text = itemText(model, lane, item, Boolean(harvestOf(lane, item)));
  const what = clip ? "Clip" : "Picture";
  const node = el(
    "button",
    {
      type: "button",
      class: `tile${chosen ? " selected" : ""}${item.mark ? " moved" : ""}`,
      "data-anchor": item.library_id,
      "aria-label": `${text === what ? what : `${what}, ${text}`}${chosen ? ", selected" : ""}`,
      ...(choosing ? { "aria-pressed": String(Boolean(chosen)) } : {}),
    },
    [
      chosen ? el("span", { class: "badge chosen", text: "✓" }) : null,
      el("img", { src: thumbUrl(item, view), loading: "lazy", decoding: "async", alt: "" }),
      clip ? el("span", { class: "badge play", text: "▶" }) : null,
      item.mark ? el("span", { class: "badge state moved", text: "↪" }) : null,
    ],
  );
  pressable(node, { scope: scope(lane), key: key(item), open: () => (location.hash = `#/lanes/${lane.id}/${encodeURIComponent(item.library_id)}`), redraw });
  return node;
}

function group(title, rows, view) {
  if (!rows.length) return null;
  return el("section", { class: "lane-group" }, [el("h2", { class: "section-title", text: title }), gallery(rows, view)]);
}

// Folded until it is opened, then open until it is closed: drawing the screen again never closes it.
function foldedGroup(title, rows, id, view) {
  if (!rows.length) return null;
  const ontoggle = ({ target }) => (target.open ? unfolded.add(id) : unfolded.delete(id));
  const open = unfolded.has(id) ? { open: "" } : {};
  return el("details", { class: "lane-group", ontoggle, ...open }, [el("summary", { text: title }), gallery(rows, view)]);
}

// What the type filter leaves of the lane, and those rows as the screen lists them, which is the order Do ▾ takes them in.
const shownOf = (lane) => typed(lane.items, lane.items, viewState());
const onScreen = (lane) => isDeleted(lane) ? deletedInOrder(shownOf(lane)) : (lane.system ? ["done"] : ["waiting", "started", "done"]).flatMap((state) => shownOf(lane).filter((item) => item.laneState === state));

function laneTools(model, lane) {
  if (selecting(scope(lane))) {
    const rows = onScreen(lane).filter((item) => !item.mark);
    const choosers = [["Select all", () => rows.map(key)]];
    if (!lane.system) choosers.push(["Select waiting", () => rows.filter((item) => item.laneState === "waiting").map(key)]);
    return selectTools(choosers, chosenCount() > MAX_AT_ONCE ? `At most ${MAX_AT_ONCE} at once` : "");
  }
  return el("div", { class: "tools" }, [
    el("span", { class: "grow" }),
    isDeleted(lane) ? null : stepButton(onScreen(lane).filter((item) => !item.mark), "lane"), // PB-4: its first 50, in screen order
    lane.items.length ? el("button", { type: "button", text: "Select", hook: "lanes.select", onclick: () => begin(scope(lane), undefined, redraw) }) : null,
  ]);
}

function selectBar(model, lane) {
  const items = onScreen(lane).filter((item) => isChosen(key(item)));
  const count = items.length;
  const many = count > MAX_AT_ONCE;
  const media = [...new Set(items.map((item) => item.media))];
  const done = (text) => () => {
    stop();
    toast(text);
  };
  const button = (text, onclick, none = false) => {
    const node = el("button", { type: "button", text, onclick });
    node.disabled = count === 0 || many || none;
    return node;
  };
  if (isDeleted(lane)) {
    const reasons = () => deleteSheet(media, items, done(t("lanes.reasons_saved_n", { n: count })), { title: t("lanes.reasons"), warn: false });
    const restored = done(t("lanes.restored_n", { n: count }));
    const buttons = [button(t("lanes.reasons"), reasons), button(t("lanes.restore"), () => (restore(items), restored()))];
    buttons.forEach((node, at) => (node.dataset.hook = ["lanes.select-reasons", "lanes.select-restore"][at]));
    return el("div", { class: "selectbar lane-selectbar" }, buttons);
  }
  const decided = items.filter((item) => !item.held); // LANE-FREE: Mark done is a Keep, never made for a held item
  return el("div", { class: "selectbar lane-selectbar" }, [
    button("Move to…", () => moveSheet(model.lists, media, items, done(`${plural(count, "item")} moved`))),
    doButton(items, "lane"),
    lane.system
      ? null
      : button("Mark done", () => (decideMany(model.lists, decided, { id: DONE }), done(`${plural(decided.length, "item")} done`)()), !decided.length),
    button("Delete", () => deleteSheet(media, items, done(`${plural(count, "item")} deleted`))),
  ]);
}

function laneOp(model, lane) {
  if (selecting(scope(lane))) return null;
  const ready = shownOf(lane).filter(fixable); // what the type filter shows, as for every other button
  if (lane.id === "rework" && ready.length) {
    return el("button", { type: "button", class: "primary wide", text: `Fix all ${Math.min(ready.length, 50)} ▸`, onclick: () => fixAll(ready, redraw) });
  }
  const rate = lane.actions.includes("rate_sitting") ? ratableIn(shownOf(lane)) : [];
  if (rate.length) return el("button", { type: "button", class: "primary wide", text: `Rate these ${Math.min(rate.length, 50)}`, onclick: () => rateThese(lane, rate) });
  return null;
}

// Everything the lane screen is drawn from. A timed refresh that finds the same leaves the screen's nodes alone, so
// pictures do not reload under a finger (GALLERY-VIEW); a change in any of it (the PC's copy, a move, a choice of view)
// draws the screen again, as before.
const stamp = (model, lane) => JSON.stringify([model?.lists.revision, model?.unsent, model?.sent, lane, viewState()]);
let seen = ""; // what the lane screen on show was drawn from

export async function showLane(id, view, again = false) {
  forgetOrder();
  await refreshLanes(again ? 15000 : 0, id);
  if (!view.alive()) return;
  if (again && drawn) {
    const model = laneModel();
    if (seen === stamp(model, model?.lanes.find((entry) => entry.id === id))) return false;
  }
  drawn = () => {
    const model = laneModel();
    const lane = model?.lanes.find((entry) => entry.id === id);
    seen = stamp(model, lane);
    if (!lane) return show("Lanes", true, el("p", { class: "muted", text: "This lane is not on the PC's list." }));
    const look = viewState();
    // A choice of view draws the screen again; one that changes what is shown narrows a selection to it.
    const change = () => {
      const y = window.scrollY; // the screen stays where it was
      if (selecting(scope(lane))) narrow(onScreen(lane).map(key));
      else redraw();
      window.scrollTo(0, y);
    };
    const shown = shownOf(lane);
    const drawnAs = (items) => items.map((item) => (look.mode === "grid" ? itemTile : itemRow)(model, lane, item, look));
    const rows = (state) => drawnAs(shown.filter((item) => item.laneState === state));
    const groups = isDeleted(lane)
      ? deletedGroups(shown).map(([title, items]) => group(`${title} (${items.length})`, drawnAs(items), look))
      : [
          group(lane.system ? "Finished this week" : "Waiting", rows(lane.system ? "done" : "waiting"), look),
          lane.system ? null : group("Started", rows("started"), look),
          lane.system ? null : foldedGroup(`Finished this week (${lane.done})`, rows("done"), id, look),
        ];
    show(
      `${lane.label} (${countText(lane)})`,
      true,
      laneTools(model, lane),
      lane.items.length ? viewBar(lane.items, { change }) : null,
      unsentLine(model),
      laneOp(model, lane),
      ...groups,
      lane.away ? el("p", { class: "muted", text: `${lane.away} more on the desk only.` }) : null,
      lane.items.length ? null : el("p", { class: "muted", text: "Nothing here." }),
      lane.items.length && !shown.length ? noMatch(look, change) : null,
      selecting(scope(lane)) ? selectBar(model, lane) : null,
    );
  };
  drawn();
}
