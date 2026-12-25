// REVIEW-LANES LANES-D: the Lanes view. #/lanes, one lane's lists and
// its items (design 3.5, 8). PHONE-NAV (owner, 2026-11-29): they have their own tab next to Review, with the total.

import { setTabCount } from "../../core/nav.js";
import { itemUndone, showLaneItem } from "./item.js";
import { leaveLanes, redraw, showLane, showLanes } from "./lanes.js";
import { endedText, forgetMoves, laneModel, noteMoves, refreshLanes } from "./model.js";

const LANE = /^[a-z][a-z0-9_]{1,31}$/;
const isLanes = (name) => name === "lanes" || name.startsWith("lanes/") || name === "review_lists";
// What the lanes hold between them, as this phone knows it; Finished is not counted.
const countTab = () => {
  const lanes = (laneModel()?.lanes || []).filter((lane) => !lane.system);
  setTabCount("lanes", lanes.reduce((sum, lane) => sum + lane.count, 0));
};
const changed = () => (redraw(), countTab());

export default {
  id: "lanes",
  order: 47,
  shows: ["item.tools@harvest"],
  via: { "item.status": [] }, // words only
  routes: [
    { pattern: "#/lanes", tab: "lanes", list: true, render: (params, view) => showLanes(view), refresh: (params, view) => showLanes(view, true) },
    {
      pattern: "#/lanes/:id",
      tab: "lanes",
      list: true,
      accepts: ({ id }) => LANE.test(id),
      render: ({ id }, view) => showLane(id, view),
      refresh: ({ id }, view) => showLane(id, view, true),
      back: () => "#/lanes",
    },
    {
      pattern: "#/lanes/:id/:item",
      tab: "lanes",
      accepts: ({ id }) => LANE.test(id),
      render: ({ id, item }, view) => showLaneItem(id, item, view),
      refresh: () => false,
      back: ({ id }) => `#/lanes/${id}`,
    },
  ],
  start({ bus, slots }) {
    slots.contribute("home.prepare", () => refreshLanes(20000));
    slots.contribute("item.status", ({ item }) => (endedText(item) ? ` · ${endedText(item)}` : ""));
    slots.contribute("nav.tabs", () => ({ id: "lanes", label: "Lanes", order: 15, hash: "#/lanes" }));
    bus.on("app:started", countTab);
    bus.on("route:start", leaveLanes);
    bus.on("decision:held", () => (noteMoves(), changed()));
    bus.on("decision:undone", (keys) => (forgetMoves(keys), changed(), itemUndone()));
    bus.on("catalog:changed", (name) => isLanes(name) && changed());
  },
};
