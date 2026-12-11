// NAME-INFO: the "More info" panel of an item or a compare. MORE-INFO-2: the panel may ask the PC for the full prompt
// and settings, and offers "Save as recipe" through the "info.recipe" slot (the recipes feature answers it).

import { infoPanel } from "./moreinfo.js";

export default {
  id: "info",
  order: 80,
  start({ slots }) {
    slots.contribute("item.info", ({ item, other }) => infoPanel(item, other, slots));
  },
};
