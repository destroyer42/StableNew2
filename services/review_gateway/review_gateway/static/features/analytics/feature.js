// ANALYTICS-2: "Analytics" under More, the PC's Analytics tab on the phone. Read only. The row is there once the PC has
// sent its page; with an older PC or gateway More is as before.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { canQueue } from "../../core/session.js";
import { askHead, forget, head } from "./copy.js";
import { render } from "./screen.js";

let button = null; // the row on screen: More may be drawn again before the first answer is here

const look = () => button && (button.hidden = !canQueue() || !head());

function row() {
  button = el("button", {
    type: "button",
    class: "wide",
    hook: "analytics.row",
    text: t("analytics.row"),
    onclick: () => (location.hash = "#/analytics"),
  });
  look();
  if (canQueue()) void askHead(); // the gateway gives the PC's sections to no other phone
  return button;
}

export default {
  id: "analytics",
  order: 78, // after the characters row (77)
  routes: [{ pattern: "#/analytics", tab: "more", render: (_params, view) => render(view), back: () => "" }],
  start({ bus, slots }) {
    slots.contribute("more.rows", () => ({ group: "pc", row: row() }));
    bus.on("catalog:changed", look);
    bus.on("session:lost", forget);
  },
};
