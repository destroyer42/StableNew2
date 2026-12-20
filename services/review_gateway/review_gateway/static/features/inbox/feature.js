// The home screen, the sections and the run grids.

import { LABELS } from "../../core/labels.js";
import { runTopic } from "../../core/live.js";
import { leaving } from "../../core/router.js";
import { SECTIONS } from "../../core/text.js";
import { redrawNeeds } from "./needs.js";
import { gridUndone, leaveGrid, renderGrid, showHome, showRun, showSection } from "./inbox.js";

const home = (params, view) => showHome(view);
const run = ({ run }, view) => showRun(decodeURIComponent(run), view);
const section = ({ id }, view) => showSection(id, view);

export default {
  id: "inbox",
  order: 10,
  routes: [
    { pattern: "#/", render: home, refresh: home, live: () => ["lists"] },
    {
      pattern: "#/run/:run",
      list: true,
      render: run,
      refresh: run,
      live: ({ run }) => [runTopic(decodeURIComponent(run))],
      back: ({ run }) => leaving(decodeURIComponent(run), false),
    },
    { pattern: "#/section/:id", list: true, accepts: ({ id }) => Boolean(SECTIONS[id]), render: section, refresh: section, live: () => ["lists"] },
  ],
  start({ bus, slots }) {
    slots.contribute("nav.tabs", () => ({ id: "review", label: LABELS.inbox.tab, order: 10, hash: "#/" }));
    bus.on("grid:wanted", renderGrid);
    bus.on("route:start", leaveGrid);
    bus.on("decision:undone", gridUndone);
    bus.on("unsent:changed", redrawNeeds);
    bus.on("requests:changed", redrawNeeds);
  },
};
