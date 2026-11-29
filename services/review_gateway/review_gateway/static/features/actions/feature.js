// Phone actions (RG-140): the row under an item.

import { actionRow, suggest } from "./actions.js";

export default {
  id: "actions",
  order: 40,
  start({ bus, slots }) {
    slots.contribute("item.tools", ({ item }) => actionRow(item));
    bus.on("item:suggest", suggest); // REVIEW-LANES: a lane's suggested action, marked or asked (Fix ▸)
  },
};
