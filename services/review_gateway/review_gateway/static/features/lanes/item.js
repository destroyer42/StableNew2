// REVIEW-LANES 3.5 and 4.3: one lane item on its own screen, and the decisions a lane makes. A move is a Keep with the
// new lane; Mark done is a Keep into the system lane "done"; Delete is an ordinary Delete with reasons. LANE-FREE: a
// held item (in its lane, not decided) is moved by another hold, and has Delete, ★ and Keep here instead. Each is one
// decideUndoably call, so one Undo takes back a whole selection. Owner, 2026-11-29: the picture gets at least 75% of the
// screen below the header; per-item actions live in their own sheets (the lane's suggested one opens its sheet), and
// the choices are one row at the bottom, clear of Undo. A Rework picture's row opens the whole Rework sheet.

import { bus } from "../../core/bus.js";
import { actionLabel } from "../../core/catalog.js";
import { closeSheet, el, sheet, show, toast } from "../../core/dom.js";
import { chooseLane, defaultLane, holdLists, keepMembers, waitsText } from "../../core/lanefree.js";
import { choiceNodes, decisionSheet, laneChips, laneText, membersFor, noteLeavingAlbum } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { DONE, laneModel, refreshLanes, suggestion } from "./model.js";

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
        el("button", { type: "button", text: "Cancel", onclick: closeSheet }),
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

// Delete from a lane: the reason chips, any warning (a request still waiting is cancelled), then Apply.
export function deleteSheet(media, items, deleted) {
  const warnings = slots.ask("delete.warn", { items }).filter(Boolean).map((warning) => warning.text);
  decisionSheet({
    verdict: "delete",
    media,
    count: items.length,
    max: 500,
    warnings,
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
    const video = el("video", { src: mediaUrl(item, "video"), poster: mediaUrl(item, "thumb"), controls: "", loop: "", playsinline: "", preload: "auto" });
    video.muted = true;
    fallback(video);
    return video;
  }
  const image = el("img", { src: mediaUrl(item, "preview"), alt: "", draggable: "false" });
  fallback(image);
  return image;
}

function statusText(model, lane, item) {
  const where = laneText(model.lists, { id: lane.id, ...(item.action ? { action: item.action } : {}) }, item.media);
  const state = item.mark === "unsent" ? "not yet sent" : item.mark === "sent" ? "waiting for the PC" : item.laneState;
  return `${where} · ${item.held ? "not decided · " : ""}${state}`;
}

export async function showLaneItem(id, libraryId, view) {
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
  const button = (text, onclick, className = "", hook = "") => el("button", { type: "button", class: className, text, onclick, hook });
  const hold = holdLists();
  const keep = (favorite) => () => {
    const stays = keepMembers(hold, item);
    decideUndoably([[item, "keep", favorite, [], stays]], BY);
    const waits = waitsText(hold, stays.lane);
    back(`${favorite ? "★ Favorite" : "Kept"}${waits ? ` · ${waits}` : ""}`)();
  };
  const choices = item.held && hold
    ? [
        button("Delete", () => deleteSheet(item.media, [item], back("Deleted")), "delete"),
        button("★ Favorite", keep(true), "favorite"),
        button("Keep", keep(false), "keep", "lanes.keep"),
      ]
    : [
        button("Move to…", () => moveSheet(model.lists, item.media, [item], back("Moved"))),
        lane.system || item.held ? null : button("Mark done", () => (decideMany(model.lists, [item], { id: DONE }), back("Done")())),
        button("Delete", () => deleteSheet(item.media, [item], back("Deleted")), "delete"),
      ];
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
  show(
    lane.label,
    true,
    el("div", { class: "triage lane-view" }, [
      el("div", { class: "status" }, [el("span", { role: "status", text: statusText(model, lane, item) })]),
      el("div", { class: "stage" }, [mediaOf(item)]),
      hold ? el("div", { class: "laneline" }, [laneChips(hold, item.media, lane.id, pick)]) : null,
      el("div", { class: "actions lane-actions" }, [
        reworkable ? button("Rework ▸", () => bus.emit("item:tools", { item, place: "rework" }), "primary") : null,
        action ? button(`${actionLabel(action)} ▸`, () => bus.emit("item:suggest", { item, action, open: true }), "primary") : null,
        ...harvest,
        ...choices,
      ]),
    ]),
  );
}
