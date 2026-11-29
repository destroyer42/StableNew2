// Phone actions (RG-140): the row under an item, or one workflow's part of it on the triage's sheets ("place").

import { actionRow } from "./actions.js";

export default {
  id: "actions",
  order: 40,
  start({ slots }) {
    slots.contribute("item.tools", ({ item, place }) => actionRow(item, place));
  },
};
