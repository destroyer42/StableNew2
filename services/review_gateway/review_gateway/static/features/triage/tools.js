// The item's actions in their workflow (owner, 2026-11-29: "the old chips should be moved to their respective
// workflow"). The review screen shows none of them under the picture. Rework holds the fixes, More like this, Another
// model, Aspect ratio and the prompt changes; Make clip holds Make video; a clip's Continue holds Continue clip and
// Again with changes (a PC with an Again lane keeps that one under Again). A lane chip, the chip row's ▸ button or (with an older PC) the band's ▸ button opens the
// workflow's sheet. What is on it is whatever the features contribute to "item.tools" for that place, so a feature
// adds its own action there without the triage knowing it.

import { closeSheet, el, sheet } from "../../core/dom.js";
import { LABELS, t } from "../../core/labels.js";
import { mediaOf } from "../../core/lists.js";
import { mediaUrl } from "../../core/media.js";
import { slots } from "../../core/slots.js";

// The place is the lane's id; "open" is the chip row's button once the lane is chosen.
export const PLACES = Object.fromEntries(
  Object.entries(LABELS.triage.place).map(([id, title]) => [id, { title, open: LABELS.triage.open[id] }]),
); // CLIP-REVIEW CR-4: "again" is Again with changes, in its own lane
const BY_MEDIA = { image: ["rework", "clip"], clip: ["continue", "again", "harvest"] };

const toolsFor = (item, place) => slots.render("item.tools", { item, place });

// The workflows that have something for this item (none without the queue grant).
export const placesOf = (item) => BY_MEDIA[mediaOf(item)].filter((place) => toolsFor(item, place).length);

export const hasTools = (item, place) => Boolean(PLACES[place]) && placesOf(item).includes(place);

// The workflow's sheet for this item, with its thumbnail so it is clear which item it is for. Each action opens its
// own sheet or screen, so this one closes first (capture runs before the action's own click).
export function openTools(item, place) {
  const tools = toolsFor(item, place);
  if (!PLACES[place] || !tools.length) return false;
  const { title } = PLACES[place];
  const body = el("div", { class: "tool-sheet", role: "group", "aria-label": title, hook: "triage.tool-sheet" }, tools);
  body.addEventListener("click", (event) => event.target.closest("button") && closeSheet(), true);
  sheet(
    el("div", { class: "tool-sheet-head" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "" }), el("h2", { text: title })]),
    body,
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "triage.tool-sheet-close" })]),
  );
  return true;
}

// With an older PC (no lists, so no lane chips): the band's second line opens the workflows for the item on screen. It
// has no Again lane, so Again with changes is on its Continue sheet.
export function toolLine(item) {
  return el(
    "div",
    { class: "toolline", role: "group", "aria-label": t("triage.workflows"), hook: "triage.workflows" },
    placesOf(item).filter((place) => place !== "again").map((place) =>
      el("button", { type: "button", text: t("triage.place_open", { place: PLACES[place].title }), hook: `triage.open-${place}`, onclick: () => openTools(item, place) }),
    ),
  );
}
