// PHONE-CONTROL P8 (CTL-QUEUE): the Queue tab takes over the core's stand-in screen.

import { refreshSection } from "../../core/catalog.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { cancelBatch } from "./batch.js";
import { changed, leave, presenceChanged, redraw, render } from "./queue.js";

// PB-5: the queue section says whether this PC cancels a batch's waiting jobs, which the receipts and the inbox's batch
// groups read, so it is kept on the phone without the Queue tab being opened.
async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection("queue");
}

export default {
  id: "queue",
  order: 75,
  routes: [{ pattern: "#/queue", tab: "queue", render, refresh: () => false }],
  start({ bus, slots: hooks }) {
    // Home is the first screen after pairing, when app:started has already passed. Nothing waits for the answer.
    hooks.contribute("home.prepare", () => void sync());
    bus.on("route:start", leave);
    bus.on("catalog:changed", changed);
    bus.on("unsent:changed", redraw);
    bus.on("requests:changed", redraw);
    bus.on("batch:cancel", ({ batch }) => cancelBatch(batch));
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
    bus.on("live:changed", (topics) => topics.includes("status") && presenceChanged());
  },
};
