// ANALYTICS-2: "Analytics" under More, the PC's Analytics tab on the phone. Read only. The row is there once the PC has
// sent its page; with an older PC or gateway More is as before.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { askHead, forget, head } from "./copy.js";
import { render } from "./screen.js";

function row() {
  const button = el("button", {
    type: "button",
    class: "wide",
    hook: "analytics.row",
    text: t("analytics.row"),
    onclick: () => (location.hash = "#/analytics"),
  });
  const look = () => (button.hidden = !head());
  look();
  askHead().then(look);
  return button;
}

export default {
  id: "analytics",
  order: 76,
  routes: [{ pattern: "#/analytics", tab: "more", render: (_params, view) => render(view), back: () => "" }],
  start({ bus, slots }) {
    slots.contribute("more.rows", () => ({ group: "pc", row: row() }));
    bus.on("session:lost", forget);
  },
};
