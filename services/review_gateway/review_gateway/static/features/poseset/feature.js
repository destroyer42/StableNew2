// REFPACK-POSE-SET: "OpenPose poses" under More. The PC draws a pinned set of OpenPose skeleton pictures (body poses x
// head angles) into its OpenPose library for a ControlNet unit to choose. This lists what the PC's "pose_set" section
// says it can draw and which pictures it holds, and asks the PC to make the ones ticked. Nothing is drawn here and
// nothing is queued: the PC shows its summary first and draws only on Confirm. With no "pose_set" section (an older PC
// or gateway) the row is not shown. Its own folder: the row sheet's unit editor is not touched.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { madeCount, openPicker } from "./picker.js";

const NAME = "pose_set";
const body = () => section(NAME)?.body || null;

function row() {
  const set = body();
  if (!canQueue() || !set) return null;
  const total = set.bodies.length * set.angles.length;
  return el("button", {
    type: "button",
    class: "wide poseset-row",
    hook: "poseset.row",
    text: `OpenPose poses · ${madeCount(set)} of ${total} made`,
    onclick: () => openPicker(),
  });
}

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(NAME);
}

export default {
  id: "poseset",
  order: 76, // after the engine sheet (74) and the Queue tab (75)
  start({ bus, slots }) {
    slots.contribute("more.rows", () => ({ group: "pc", row: row() }));
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
