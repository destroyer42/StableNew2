// MODEL-PAGE: "Models" under More, one page per picture model. Read only. The row is there once the PC has sent its
// records; Learned, Learning tests and Analytics open the same pages, which say when the PC app is too old to send any.

import { el } from "../../core/dom.js";
import { canQueue } from "../../core/session.js";
import { COPY } from "./copy.js";
import { askHead, forget, head } from "./data.js";
import { showEntry, showList, showModel } from "./screen.js";

let button = null; // the row on screen: More may be drawn again before the first answer is here

const look = () => button && (button.hidden = !canQueue() || !head());

function row() {
  button = el("button", { type: "button", class: "wide", hook: "models.open", text: COPY.row, onclick: () => (location.hash = "#/models") });
  look();
  if (canQueue()) void askHead(); // the gateway gives the PC's sections to no other phone
  return button;
}

// The button other screens show: one model by its key or by its catalogue entry, or the list.
const link = ({ key, entry, hook }) => {
  const hash = key ? `#/model/${encodeURIComponent(key)}` : entry ? `#/model/entry/${encodeURIComponent(entry)}` : "#/models";
  return el("button", { type: "button", hook, text: key || entry ? COPY.link : COPY.all, onclick: () => (location.hash = hash) });
};

export default {
  id: "models",
  order: 79, // after Analytics (78)
  routes: [
    { pattern: "#/models", tab: "more", list: true, returns: true, render: (_params, view) => showList(view) },
    { pattern: "#/model/:id", follows: true, returns: true, render: ({ id }, view) => showModel(id, view) },
    { pattern: "#/model/entry/:id", follows: true, returns: true, render: ({ id }, view) => showEntry(id, view) },
  ],
  start({ bus, slots }) {
    slots.contribute("more.rows", () => ({ group: "pc", row: row() }));
    slots.contribute("model.links", link);
    bus.on("catalog:changed", look);
    bus.on("session:lost", forget);
  },
};
