// Phone actions (RG-140): the row under an item, or one workflow's part of it on the triage's sheets ("place").

import { actionRow, suggest } from "./actions.js";

export default {
  id: "actions",
  order: 40,
  serves: ["item.tools@rework", "item.tools@clip", "item.tools@continue", "item.tools@storyboard", "item.tools@whole"],
  shows: ["form.tools@item"],
  start({ bus, slots }) {
    slots.contribute("item.tools", ({ item, place }) => actionRow(item, place));
    bus.on("item:suggest", suggest); // REVIEW-LANES: a lane's Fix ▸ asks its action
  },
};
