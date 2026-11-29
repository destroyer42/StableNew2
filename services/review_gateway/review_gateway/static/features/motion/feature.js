// MOTION-PROMPTS: motion words to pick from under the clip sheets' forms (Make a clip, Again with changes, Continue):
// saved, suggested by the PC's AI, or from clips that were kept. Picking fills the motion field; nothing is queued.

import { canQueue, loadScopes } from "../../core/session.js";
import { motionTools, sync } from "./motion.js";

async function refresh() {
  await loadScopes();
  if (canQueue()) await sync();
}

export default {
  id: "motion",
  order: 83, // after Recipes (72), before AI help (87)
  start({ bus, slots }) {
    slots.contribute("form.tools", (context) => (canQueue() ? motionTools(context) : null));
    bus.on("app:started", refresh);
    bus.on("app:refresh", refresh);
  },
};
