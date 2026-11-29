// REVIEW-LANES LANES-D: the Lanes view. Its row on Review home (the review.home slot), #/lanes, one lane's lists and
// its items, under the Review tab (design 3.5, 8).

import { showLaneItem } from "./item.js";
import { homeRow, leaveLanes, redraw, showLane, showLanes } from "./lanes.js";
import { forgetMoves, noteMoves, refreshLanes } from "./model.js";

const LANE = /^[a-z][a-z0-9_]{1,31}$/;
const isLanes = (name) => name === "lanes" || name.startsWith("lanes/") || name === "review_lists";

export default {
  id: "lanes",
  order: 47,
  routes: [
    { pattern: "#/lanes", list: true, render: (params, view) => showLanes(view), refresh: (params, view) => showLanes(view, true) },
    {
      pattern: "#/lanes/:id",
      list: true,
      accepts: ({ id }) => LANE.test(id),
      render: ({ id }, view) => showLane(id, view),
      refresh: ({ id }, view) => showLane(id, view, true),
      back: () => "#/lanes",
    },
    {
      pattern: "#/lanes/:id/:item",
      accepts: ({ id }) => LANE.test(id),
      render: ({ id, item }, view) => showLaneItem(id, item, view),
      refresh: () => false,
      back: ({ id }) => `#/lanes/${id}`,
    },
  ],
  start({ bus, slots }) {
    slots.contribute("home.prepare", () => refreshLanes(20000));
    slots.contribute("review.home", homeRow);
    bus.on("route:start", leaveLanes);
    bus.on("decision:held", () => (noteMoves(), redraw()));
    bus.on("decision:undone", (keys) => (forgetMoves(keys), redraw()));
    bus.on("catalog:changed", (name) => isLanes(name) && redraw());
  },
};
