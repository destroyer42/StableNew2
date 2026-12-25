// PHONE-CONTROL P6 (CTL-LEARN): Learning tests from the phone. Create > Learning tests lists the PC's proposed next
// tests and the recent ones, and "Test a setting" varies one setting on a picture's own recipe (picked there, or from
// a rework sheet's settings, so the picture view gains no row). The pictures are rated blind in Rate. Until the PC has
// published its "learning" section nothing here is shown.
// LOOP-3: "Learned" (learned.js), a row on Review home and under More once the PC publishes its "learned" section.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { openTest } from "./builder.js";
import { learnedRow, nextTest, redrawLearned, showCardTest, showLearned } from "./learned.js";
import { redrawTests, showPicker, showTests } from "./tests.js";

const offered = () => Boolean(section("learning")?.body?.variables?.length);

async function sync() {
  await loadScopes();
  if (canQueue()) await Promise.all([refreshSection("learning"), refreshSection("learned")]);
}

const card = () => ({
  id: "learn",
  order: 68,
  hook: "create.learn",
  title: t("create.learn.title"),
  summary: t("create.learn.summary"),
  reason: !canQueue() ? t("create.needs_queue") : offered() ? "" : t("create.learn.off"),
  open: () => (location.hash = "#/create/tests"),
});

// Under the settings of a sheet about one picture (a rework, Edit prompt): try the setting on its recipe instead.
const formTool = ({ item }) =>
  item && item.kind === "image" && canQueue() && offered()
    ? el("button", { type: "button", text: "Test a setting", onclick: () => openTest(item) })
    : null;

export default {
  id: "learn",
  order: 68,
  serves: ["form.tools@item"],
  routes: [
    { pattern: "#/create/tests", tab: "create", render: (params, view) => showTests(view), back: () => "#/create" },
    {
      pattern: "#/create/tests/picture",
      tab: "create",
      render: (params, view) => showPicker(view),
      back: () => "#/create/tests",
    },
    // Opened from Review or from More: the tab and Back stay with the one it was opened from.
    { pattern: "#/learned", follows: true, returns: true, render: (params, view) => showLearned(view) },
    {
      pattern: "#/learned/test/:id",
      follows: true,
      accepts: ({ id }) => /^prp-[0-9a-f]{16}$/.test(id),
      render: ({ id }, view) => showCardTest(id, view),
      back: () => "#/learned",
    },
  ],
  start({ bus, slots }) {
    slots.contribute("create.cards", card);
    slots.contribute("form.tools", formTool);
    slots.contribute("home.prepare", () => void sync());
    slots.contribute("review.home", learnedRow);
    slots.contribute("model.next", nextTest);
    slots.contribute("more.rows", () => ({ group: "improve", row: learnedRow() }));
    bus.on("catalog:changed", (name) => name === "learned" && redrawLearned());
    bus.on("catalog:changed", (name) => name === "learning" && redrawTests());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
