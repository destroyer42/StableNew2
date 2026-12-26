// EYE-REPAIR-PASS: "Repair eyes" on a finished image's Rework sheet. The PC redraws only the eyes with the picture's own
// SDXL checkpoint, on ComfyUI, and shows its summary (strength and words can be changed there) before anything is queued.
// A picture it cannot repair is refused with the PC's reason. Nothing is offered until the PC's "fix_eyes" section says
// so (an older PC or gateway has none). With the PC away the request waits on the phone, like the other actions.

import { actionLabel, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue } from "../../core/session.js";

const ACTION = "fix_eyes";
const offered = () => canQueue() && Boolean(section("fix_eyes")?.body?.offered);

const button = (bus, item, place) =>
  item.kind === "image" && place === "rework" && offered()
    ? el("div", { class: "fixes" }, [
        el("button", {
          type: "button",
          text: actionLabel(ACTION),
          hook: "eyes.repair",
          onclick: () => bus.emit("item:suggest", { item, action: ACTION, open: true }),
        }),
      ])
    : null;

export default {
  id: "eyes",
  order: 41, // right after the fixes (40): the same sheet
  sections: ["fix_eyes"],
  serves: ["item.tools@rework"],
  start({ bus, slots }) {
    slots.contribute("item.tools", ({ item, place }) => button(bus, item, place));
  },
};
