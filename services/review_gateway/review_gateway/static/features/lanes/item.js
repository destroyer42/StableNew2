// REVIEW-LANES 3.5 and 4.3: one lane item on its own screen, and the decisions a lane makes. A move is a Keep with the
// new lane; Mark done is a Keep into the system lane "done"; Delete is an ordinary Delete with reasons. LANE-FREE: a
// held item (in its lane, not decided) is moved by another hold, and has Delete, ★ and Keep here instead. Each is one
// decideUndoably call, so one Undo takes back a whole selection. Owner, 2026-11-29: the picture gets at least 75% of the
// screen below the header; per-item actions live in their own sheets (the lane's suggested one opens its sheet), and
// the choices are one row at the bottom, clear of Undo. A Rework picture's row opens the whole Rework sheet.

import { bus } from "../../core/bus.js";
import { actionLabel } from "../../core/catalog.js";
import { closeSheet, el, sheet, show, toast } from "../../core/dom.js";
import { batchId } from "../../core/drafts.js";
import { chooseLane, defaultLane, holdLists, keepMembers, waitsText } from "../../core/lanefree.js";
import { choiceNodes, decisionSheet, laneChips, laneText, membersFor, noteLeavingAlbum } from "../../core/lists.js";
import { clipPreload, mediaUrl, soundButtonFor } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { itemScreen, swipeStage } from "../../core/itemscreen.js";
import { icon } from "../../core/kit/icons.js";
import { openSheet } from "../../core/kit/sheet.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { isDeleted, placesOf, reasonNodes, restoreOne } from "./deleted.js";
import { DONE, endedText, laneModel, refreshLanes, suggestion } from "./model.js";

const BY = "lanes";
const MAX_REASONS = 8;

// One Keep per item into ``lane`` (null: the default lane). Each item keeps the reasons it had unless new ones were
// chosen, so a move never loses why it was kept or rescued.
export function decideMany(lists, items, lane, chosen = {}) {
  const choices = items.map((item) => {
    if (item.held) {
      if (item.album) noteLeavingAlbum({ album: { name: item.album } }, lane);
      return [item, "hold", false, [], { lane: lane || { id: defaultLane(lists, item) }, lists_revision: lists.revision }];
    }
    const members = membersFor(lists, { verdict: "keep", reasons: chosen.reasons || [], note: chosen.note || "", lane });
    if (!members.reasons && item.reasons.length) {
      members.reasons = item.reasons.slice(0, MAX_REASONS);
      members.lists_revision = lists.revision;
    }
    if (item.album) noteLeavingAlbum({ album: { name: item.album } }, members.lane);
    return [item, "keep", Boolean(item.favorite), [], members];
  });
  return decideUndoably(choices, BY);
}

// "Move to…": the lane chips (one group at a time), then Move. ``moved`` is called once the decisions are made.
export function moveSheet(lists, media, items, moved) {
  const state = { verdict: "keep", reasons: [], note: "", lane: null, why: false };
  const draw = () =>
    sheet(
      el("h2", { text: items.length === 1 ? "Move to…" : `Move ${items.length} to…` }),
      el("p", { class: "muted", text: `→ ${laneText(lists, state.lane, [media].flat()[0])}` }),
      ...choiceNodes(lists, media, state, { change: draw, cancel: draw }),
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", text: "Close", onclick: closeSheet }),
        el("button", {
          type: "button",
          class: "primary",
          text: "Move",
          onclick: () => {
            closeSheet();
            decideMany(lists, items, state.lane, state);
            moved();
          },
        }),
      ]),
    );
  draw();
}

// Delete from a lane: the reason chips, any warning (a request still waiting is cancelled), then Apply. ``title`` and
// ``warn: false`` are for items deleted before, which only get their reasons.
export function deleteSheet(media, items, deleted, { title = "", warn = true } = {}) {
  const warnings = !warn ? [] : slots.ask("delete.warn", { items }).filter(Boolean).map((warning) => warning.text);
  decisionSheet({
    verdict: "delete",
    media,
    draft: batchId("why", items),
    count: items.length,
    max: 500,
    warnings,
    title,
    apply: ({ tags, members }) => {
      decideUndoably(items.map((item) => [item, "delete", false, tags, members]), BY);
      deleted();
    },
  });
}

// The picture, at its phone size; the original only when there is no phone rendition.
function mediaOf(item) {
  const fallback = (node) =>
    node.addEventListener("error", () => node.getAttribute("src").endsWith("/original") || node.setAttribute("src", mediaUrl(item, "original")));
  if (item.kind === "video") {
    const video = el("video", { src: mediaUrl(item, "video"), poster: mediaUrl(item, "thumb"), controls: "", loop: "", playsinline: "", preload: clipPreload() });
    video.muted = true;
    fallback(video);
    return video;
  }
  const image = el("img", { src: mediaUrl(item, "preview"), alt: "", draggable: "false" });
  fallback(image);
  return image;
}

function statusText(model, lane, item) {
  if (isDeleted(lane)) {
    const sent = item.mark && t(item.mark === "unsent" ? "lanes.not_yet_sent" : "lanes.sent");
    return [t("lanes.deleted"), sent].filter(Boolean).join(" · ");
  }
  const where = laneText(model.lists, { id: lane.id, ...(item.action ? { action: item.action } : {}) }, item.media);
  const state = item.mark === "unsent" ? "not yet sent" : item.mark === "sent" ? "sent" : item.laneState;
  return [where, item.held ? "not decided" : "", endedText(item), state].filter(Boolean).join(" · ");
}

let undone = null; // draws the deleted item on screen again: Undo took back what it says

export const itemUndone = () => undone?.();

export async function showLaneItem(id, libraryId, view) {
  undone = null;
  await refreshLanes(60000, id);
  if (!view.alive()) return;
  const model = laneModel();
  const lane = model?.lanes.find((entry) => entry.id === id);
  const wanted = decodeURIComponent(libraryId);
  const item = lane?.items.find((entry) => entry.library_id === wanted);
  if (!item) return show(lane?.label || "Lanes", true, el("p", { class: "muted", text: "This item is not in this lane any more." }));
  const back = (text) => () => {
    toast(text);
    location.hash = `#/lanes/${id}`;
  };
  // A Rework picture opens the Rework sheet, whatever its decision named; the other lanes ask their one action.
  const reworkable = lane.id === "rework" && item.media === "image";
  const action = !reworkable && item.laneState === "waiting" ? suggestion(lane, item) : "";
  const button = (text, onclick, className = "") => el("button", { type: "button", class: className, text, onclick });
  const hold = holdLists();
  const keep = (favorite) => () => {
    const stays = keepMembers(hold, item);
    decideUndoably([[item, "keep", favorite, [], stays]], BY);
    const waits = waitsText(hold, stays.lane);
    back(`${favorite ? "★ Favorite" : "Kept"}${waits ? ` · ${waits}` : ""}`)();
  };
  const bar = (className, text, onclick, hook = "") => el("button", { type: "button", class: className, text, onclick, hook });
  const remove = () => deleteSheet(item.media, [item], back("Deleted"));
  const done = () => (decideMany(model.lists, [item], { id: DONE }), back("Done")());
  const canDone = !(lane.system || item.held);
  // PHONE-UX-09A-2: left, middle, right as on the decide screen: Delete first. A held item decides (Delete | Favorite |
  // Keep); another lane item moves or finishes.
  const deleted = isDeleted(lane);
  const again = () => restoreOne(item, () => (location.hash = `#/lanes/${id}`));
  const choices = deleted
    ? [bar("keep", t("lanes.restore"), again, "lanes.restore")]
    : item.held && hold
    ? [bar("delete", t("triage.delete"), remove, "lanes.delete"), bar("favorite", t("triage.favorite_button"), keep(true), "lanes.favorite"), bar("keep", t("triage.keep"), keep(false), "lanes.keep")]
    : [bar("delete", t("triage.delete"), remove, "lanes.delete"), bar("", "Move to…", () => moveSheet(model.lists, item.media, [item], back("Moved")), "lanes.move"), canDone ? bar("keep", "Mark done", done, "lanes.done") : null];
  const swipes = deleted ? { keep: again } : item.held && hold ? { delete: remove, favorite: keep(true), keep: keep(false) } : { delete: remove }; // PHONE-UX-09A-NITS: Mark done is a button only
  // Choosing another lane stays on this item, now in that lane, and opens what the lane can do.
  const pick = (chosen) => {
    if (chosen.id === lane.id && !chosen.album) return bus.emit("item:tools", { item, place: chosen.id });
    if (!chooseLane(item, chosen)) return;
    history.replaceState(null, "", `#/lanes/${chosen.id}/${item.library_id}`);
    showLaneItem(chosen.id, libraryId, view).then(() => bus.emit("item:tools", { item, place: chosen.id }));
  };
  // PHONE-MOTION: a clip in the Harvest lane is harvested from here; a finished one can be cut again.
  const harvest = lane.id === "harvest" || lane.id === DONE ? slots.render("item.tools", { item, place: "harvest" }) : [];
  for (const node of harvest) node.classList.add("primary");
  const media = mediaOf(item);
  const [info, ...notes] = slots.render("item.info", { item });
  info?.prepend(...notes);
  const stage = el("div", { class: "stage" }, [media, info, soundButtonFor(item, media)]);
  swipeStage(stage, {
    media,
    items: 1,
    blocked: (event) => (media.tagName === "VIDEO" && event.clientY > media.getBoundingClientRect().bottom - 72) || !!event.target.closest(".info"),
    allows: (choice) => choice !== "keep" || !!swipes.keep,
    onDecide: (choice) => swipes[choice]?.(),
    hook: "lanes.swipe-hint",
  });
  const places = deleted ? placesOf(lane.items, item) : lane.items;
  const index = places.indexOf(item);
  const go = (offset) => () => {
    const other = places[index + offset];
    if (other) location.replace(`#/lanes/${id}/${other.library_id}`);
  };
  const control = (name, label, onclick, hook, disabled = false) => {
    const node = el("button", { type: "button", "aria-label": label, onclick, hook }, [icon(name)]);
    node.disabled = disabled;
    return node;
  };
  const top = el("div", { class: "strip", hook: "lanes.strip" }, [
    control("close", t("core.close"), () => (location.hash = `#/lanes/${id}`), "lanes.close"),
    control("previous", t("triage.previous_item"), go(-1), "lanes.previous", index <= 0),
    el("div", { class: "strip-position" }, [el("span", { hook: "lanes.position", text: t("triage.position", { n: index + 1, total: places.length }) })]),
    control("next", t("triage.next_item"), go(1), "lanes.next", index < 0 || index >= places.length - 1),
    el("div", { class: "strip-status" }),
    info ? control("info", t("triage.info"), () => openInfo(info), "lanes.info") : null,
  ]);
  const state = el("span", { role: "status", text: statusText(model, lane, item), hook: "lanes.state" });
  if (deleted) undone = () => view.alive() && showLaneItem(id, libraryId, view);
  const tray = [
    el("div", { class: "status" }, [state]),
    deleted ? reasonNodes(model.lists, item, () => (state.textContent = statusText(model, lane, { mark: "unsent" }))) : null,
    hold && !deleted ? el("div", { class: "laneline" }, [laneChips(hold, item.media, lane.id, pick)]) : null,
    reworkable ? button("Rework ▸", () => bus.emit("item:tools", { item, place: "rework" }), "primary") : null,
    action ? button(`${actionLabel(action)} ▸`, () => bus.emit("item:suggest", { item, action, open: true }), "primary") : null,
    ...harvest,
  ].filter(Boolean);
  show(
    lane.label,
    true,
    itemScreen({
      kind: "triage decide lane-view",
      top,
      stage,
      tray,
      choices: choices.filter(Boolean),
      last: [],
      hooks: { stage: "lanes.stage", tray: "lanes.tray", choices: "lanes.choices" },
    }),
  );
}

// Info, in a half sheet: the panel waits hidden in the stage and is lent to the sheet.
function openInfo(info) {
  const home = info.parentNode;
  info.hidden = false;
  const close = el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "lanes.info-close" });
  const node = openSheet({ title: t("triage.info"), size: "half" }, info, el("div", { class: "sheet-actions" }, [close]));
  node.classList.add("info-sheet");
  node.addEventListener("sheetclosed", () => {
    info.hidden = true;
    home.append(info);
  });
}
