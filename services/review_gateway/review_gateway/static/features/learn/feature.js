// PHONE-CONTROL P6 (CTL-LEARN): Learning tests from the phone. Create > Learning tests lists the PC's proposed next
// tests and the recent ones, and "Test a setting" varies one setting on a picture's own recipe (picked there, or from
// a rework sheet's settings, so the picture view gains no row). The pictures are rated blind in Rate. Until the PC has
// published its "learning" section nothing here is shown.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { openTest } from "./builder.js";
import { showPicker, showTests } from "./tests.js";

const offered = () => Boolean(section("learning")?.body?.variables?.length);

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection("learning");
}

const card = () =>
  offered()
    ? el("button", { type: "button", class: "wide", text: "Learning tests", onclick: () => (location.hash = "#/create/tests") })
    : null;

// Under the settings of a sheet about one picture (a rework, Edit prompt): try the setting on its recipe instead.
const formTool = ({ item }) =>
  item && item.kind === "image" && canQueue() && offered()
    ? el("button", { type: "button", text: "Test a setting", onclick: () => openTest(item) })
    : null;

export default {
  id: "learn",
  order: 68,
  routes: [
    { pattern: "#/create/tests", tab: "create", render: (params, view) => showTests(view), back: () => "#/create" },
    {
      pattern: "#/create/tests/picture",
      tab: "create",
      render: (params, view) => showPicker(view),
      back: () => "#/create/tests",
    },
  ],
  start({ bus, slots }) {
    slots.contribute("create.cards", card);
    slots.contribute("form.tools", formTool);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
