// HELP-WIKI HW-6: "Help" under More. Search, the areas and the pages of help/, shipped with the site (../../help/), so
// they are there offline. Each page has an address (#/help/<id>), so Back works. Read only; nothing is asked of the PC.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { showList, showPage, backFrom, startOver } from "./screen.js";

const moreRow = () =>
  el("button", {
    type: "button",
    class: "wide",
    hook: "help.row",
    text: t("help.row"),
    onclick: () => (startOver(), (location.hash = "#/help")),
  });

export default {
  id: "help",
  order: 91, // the last row before Settings
  routes: [
    { pattern: "#/help", tab: "more", list: true, render: () => showList(), back: () => "#/more" },
    { pattern: "#/help/:id", tab: "more", render: ({ id }) => showPage(id), back: () => backFrom() },
  ],
  start({ slots }) {
    slots.contribute("more.rows", () => ({ group: "phone", row: moreRow() }));
  },
};
