// PHONE-MOTION PM-1: Harvest from the phone. A "Harvest ▸" button for a clip in the Harvest lane (on its lane screens,
// and on the triage's Harvest sheet) opens the harvest screen, which asks the PC to cut the marked frames into its
// Motion Library. Offered only while the PC's lists say it takes that (an older PC or gateway: the lane stays desk
// only), and only to a phone that may queue.

import { el } from "../../core/dom.js";
import { offersHarvest, openHarvest, returnTo, showHarvest } from "./screen.js";

const button = (item) =>
  el("button", {
    type: "button",
    class: "harvest-open",
    text: "Harvest ▸",
    onclick: (event) => {
      event.stopPropagation(); // on a lane's row, the row itself opens the item
      openHarvest(item);
    },
  });

export default {
  id: "harvest",
  order: 48,
  serves: ["item.tools@harvest"],
  routes: [
    {
      pattern: "#/harvest/:item",
      tab: "lanes",
      render: ({ item }, view) => showHarvest(decodeURIComponent(item), view),
      refresh: () => false, // the marks on screen stay as they are
      back: returnTo,
    },
  ],
  start({ slots }) {
    slots.contribute("item.tools", ({ item, place }) => (place === "harvest" && offersHarvest(item) ? button(item) : null));
  },
};
