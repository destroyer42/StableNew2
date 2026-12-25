// MOTION-PROMPTS: motion words to pick from under the clip sheets' forms (Make a clip, Again with changes, Continue):
// saved, suggested by the PC's AI, or from clips that were kept. Picking fills the motion field; nothing is queued.
// The PC's list is read when "Motion ideas" opens, so nothing here runs while other screens start.

import { canQueue } from "../../core/session.js";
import { motionTools } from "./motion.js";

export default {
  id: "motion",
  order: 83, // after Recipes (72), before AI help (87)
  serves: ["form.tools@item", "form.tools@batch"],
  start({ slots }) {
    const tools = (context) => (canQueue() ? motionTools(context) : null);
    slots.contribute("form.tools", tools);
    // Only Branch take: the other words boxes are fallbacks for a PC that publishes no clip forms.
    slots.contribute("words.tools", (context) => (context.target === "branch_take" ? tools(context) : null));
  },
};
