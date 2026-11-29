// PHONE-CONTROL P4: the clip lab. "Make video", "Continue clip" and "Again with changes" open sheets with their
// settings once the PC has published its video engines; Create has the Clip lab, and a group of variants is compared
// clip by clip. Without that list (an older PC or gateway) the screens are as before.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { showClipLab } from "./picker.js";
import { openClipSheet } from "./sheets.js";
import { claimVariants } from "./variants.js";

const offered = () => Boolean(section("engines")?.body?.engines?.length);
const OWN = new Set(["make_video", "continue_clip", "rerun_clip"]);

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection("engines");
}

// After the "queued" feature, which takes the request first when the PC is away.
function takeAction({ why, item, action }) {
  if (why !== "ask" || !OWN.has(action) || !offered()) return false;
  openClipSheet(item, action);
  return true;
}

// On the triage it is on a clip's Continue sheet with Continue clip (owner, 2026-11-29).
function again(item, place) {
  if (item.kind !== "video" || !canQueue() || !offered() || (place && place !== "continue")) return null;
  return el("div", { class: "clip-again", role: "group", "aria-label": "Clip" }, [
    el("button", {
      type: "button",
      text: "Again with changes",
      onclick: () => slots.claim("action.open", { why: "ask", item, action: "rerun_clip" }),
    }),
  ]);
}

// Only once the PC has published its engines; until then Create is as before.
const card = () =>
  offered()
    ? el("button", { type: "button", class: "wide", text: "Clip lab", onclick: () => (location.hash = "#/create/clip") })
    : null;

export default {
  id: "clips",
  order: 65,
  routes: [{ pattern: "#/create/clip", tab: "create", render: (params, view) => showClipLab(view), back: () => "#/create" }],
  start({ bus, slots: hooks }) {
    hooks.contribute("create.cards", card);
    hooks.contribute("action.open", takeAction);
    hooks.contribute("item.tools", ({ item, place }) => again(item, place));
    hooks.contribute("item.view", claimVariants);
    // Home is the first screen after pairing, when app:started has already passed. Nothing waits for the answer.
    hooks.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
