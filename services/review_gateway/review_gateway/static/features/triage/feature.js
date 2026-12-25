// The triage stream, its item view and the full-resolution viewer.

import { runTopic } from "../../core/live.js";
import { leaving } from "../../core/router.js";
import { startChips } from "./chips.js";
import {
  addTags,
  moveOnAfterRework,
  refreshTriage,
  renderItem,
  showTriage,
  updateTriageStatus,
} from "./triage.js";
import { updateSummary } from "./summary.js";
import { openTools } from "./tools.js";
import { closeViewer } from "../../core/viewer.js";

export default {
  id: "triage",
  order: 20,
  shows: ["item.tools@rework", "item.tools@clip", "item.tools@continue", "item.tools@again", "item.tools@harvest", "item.tools@storyboard"],
  routes: [
    {
      pattern: "#/triage/:run/:item?",
      render: ({ run, item }, view) => showTriage(decodeURIComponent(run), item, view),
      refresh: (params, view) => refreshTriage(view),
      live: ({ run }) => [runTopic(decodeURIComponent(run))],
      back: ({ run }) => leaving(decodeURIComponent(run), true),
    },
  ],
  start({ bus }) {
    bus.on("route:start", closeViewer);
    bus.on("items:changed", updateTriageStatus);
    bus.on("items:changed", updateSummary);
    bus.on("item:restored", renderItem);
    bus.on("tags:wanted", addTags);
    bus.on("rework:closed", moveOnAfterRework);
    bus.on("item:tools", ({ item, place }) => openTools(item, place)); // a lane item's Rework sheet
    startChips();
  },
};
