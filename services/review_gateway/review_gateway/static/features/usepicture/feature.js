// PHONE-PICTURE-TOOLS: "Use this picture" on a picture's Rework sheet, and wherever "item:suggest" asks for it (Create >
// From a picture). Everything waits for the PC's "use_picture" section: with none (an older PC or gateway) nothing is
// offered and the page is as it was.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { canQueue } from "../../core/session.js";
import { ACTION, offered, openTools } from "./tools.js";

const button = (item, place) =>
  item.kind === "image" && place === "rework" && canQueue() && offered()
    ? el("div", { class: "usepicture-open" }, [
        el("button", { type: "button", text: t("usepicture.title"), hook: "usepicture.open", onclick: () => openTools(item) }),
      ])
    : null;

// Taken before the "queued" feature: the form has its own way to wait for the PC.
function takeAction({ why, item, action }) {
  if (why !== "ask" || action !== ACTION || item.kind !== "image") return false;
  openTools(item);
  return true;
}

export default {
  id: "usepicture",
  order: 49, // after Run again (46): the same sheet
  sections: ["use_picture", "paint_part"],
  serves: ["item.tools@rework"],
  shows: ["form.tools@item"],
  start({ slots }) {
    slots.contribute("item.tools", ({ item, place }) => button(item, place));
    slots.contribute("action.open", takeAction);
  },
};
