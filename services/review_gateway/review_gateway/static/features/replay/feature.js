// PHONE-RERUN: "Run again" on a finished image's Rework sheet. The PC runs the exact recipe again, or, when steps, cfg
// or the seed are changed, a variation of it, through its own replay path, and shows "original → new" in its summary
// before anything is queued. A model or workflow version the PC no longer has is refused with its reason (never run on
// the current one). Everything here waits for the PC's "replay" section: with none (an older PC, or the gateway's
// feature off) nothing is offered. With the PC away the request waits on the phone, like the other actions.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";

const ACTION = "replay_job";
const offered = () => canQueue() && Boolean(section("replay")?.body?.actions?.includes(ACTION));

const button = (bus, item, place) =>
  item.kind === "image" && place === "rework" && offered()
    ? el("div", { class: "replay-open" }, [
        el("button", { type: "button", text: "Run again", onclick: () => bus.emit("item:suggest", { item, action: ACTION, open: true }) }),
      ])
    : null;

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection("replay");
}

export default {
  id: "replay",
  order: 46, // after Edit prompt (45): the same sheet
  serves: ["item.tools@rework"],
  start({ bus, slots }) {
    slots.contribute("item.tools", ({ item, place }) => button(bus, item, place));
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
