// PHONE-CONTROL P8 (CTL-QUEUE): the Queue tab takes over the core's stand-in screen.

import { cancelBatch } from "./batch.js";
import { changed, leave, presenceChanged, redraw, render } from "./queue.js";

export default {
  id: "queue",
  order: 75,
  // PB-5: it says whether this PC cancels a batch's waiting jobs, which the receipts and the inbox's batch groups read, so
  // it is kept on the phone without the Queue tab being opened.
  sections: ["queue"],
  routes: [{ pattern: "#/queue", tab: "queue", render, refresh: () => false }],
  start({ bus, slots: hooks }) {
    bus.on("route:start", leave);
    bus.on("catalog:changed", changed);
    bus.on("unsent:changed", redraw);
    bus.on("requests:changed", redraw);
    bus.on("batch:cancel", ({ batch }) => cancelBatch(batch));
    bus.on("live:changed", (topics) => topics.includes("status") && presenceChanged());
  },
};
