// PHONE-MOTION PM-3: Follow a movement. A picture or a clip is made to follow one of the PC's harvested movements: from
// "Follow this ▸" under a movement, from a picture's or clip's workflow sheet, or from the chips at the top of Make a
// clip. The PC prepares and lines the movement up, shows a summary, and queues it through its own Preview and queue.
// Everything here waits for the PC's "follow_engine" section; with none (an older PC or gateway) nothing is offered and
// the screens are as before.

import { refreshSection } from "../../core/catalog.js";
import { NAME as STARTS } from "../../core/characterstarts.js";
import { closeSheet, el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { NAME, engine } from "./model.js";
import { openFollow, returnTo, showFollow } from "./screen.js";

const offered = () => canQueue() && engine() !== null;

async function sync() {
  await loadScopes();
  if (canQueue()) await Promise.all([refreshSection(NAME), refreshSection("motions"), refreshSection(STARTS)]);
}

// On the Make clip workflow for a picture and the Continue workflow for a clip.
const tools = ({ item, place }) =>
  offered() && ((item.kind === "image" && place === "clip") || (item.kind === "video" && place === "continue"))
    ? el("div", { class: "follow-open" }, [el("button", { type: "button", text: "Follow a movement ▸", onclick: () => openFollow({ item }) })])
    : null;

const follow = ({ movement }) =>
  offered() ? el("button", { type: "button", class: "follow-this", hook: "follow.this", text: "Follow this ▸", onclick: () => openFollow({ movement: movement.id }) }) : null;

// At the top of the Make a clip sheet: today's way, and this one.
const modes = ({ item }) =>
  offered() && item.kind === "image"
    ? el("div", { class: "chips follow-modes", role: "group", "aria-label": "How the clip moves" }, [
        el("button", { type: "button", text: "From words", "aria-pressed": "true" }),
        el("button", { type: "button", text: "Follow a movement", "aria-pressed": "false", onclick: () => (closeSheet(), openFollow({ item })) }),
      ])
    : null;

export default {
  id: "follow",
  order: 73, // after Movements (71) and Recipes (72): it adds a button to the first
  serves: ["item.tools@clip", "item.tools@continue"],
  routes: [{ pattern: "#/follow", tab: "create", render: (params, view) => showFollow(view), refresh: () => false, back: returnTo }],
  start({ bus, slots }) {
    slots.contribute("item.tools", tools);
    slots.contribute("movement.tools", follow);
    slots.contribute("clip.modes", modes);
    slots.contribute("home.prepare", () => void sync());
    // PHONE-ENGINE: Align to my picture, from an engine's sheet; the sheet it was asked from is under the Make a clip sheet.
    bus.on("follow:open", ({ item }) => offered() && item?.kind === "image" && (closeSheet(), openFollow({ item })));
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
