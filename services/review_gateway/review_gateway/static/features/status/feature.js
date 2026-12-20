// The PC's state in the header and on the home screen, and the admin "Update the PC" screen.

import { api } from "../../core/api.js";
import { headerLine, showUpdate, statusNeeds, updateLink, updateNeed } from "./status.js";

const update = (params, view) => showUpdate(view);
// Kept fresh on every screen; the home screen hands over the status it has just read instead.
const fetchLine = () =>
  api("/api/status").then(headerLine, () => {}); // a phone that cannot reach the gateway keeps the last line

export default {
  id: "status",
  order: 50,
  routes: [{ pattern: "#/update", tab: "more", render: update, refresh: update, live: () => ["status", "actions"] }],
  start({ bus, slots }) {
    slots.contribute("home.needs", ({ status }) => [...statusNeeds(status), updateNeed()]);
    slots.contribute("home.bottom", () => updateLink());
    slots.contribute("more.rows", () => ({ group: "pc", row: updateLink() }));
    bus.on("app:started", () => location.hash.replace(/^#\/?/, "") && fetchLine());
    bus.on("app:refresh", fetchLine);
    bus.on("live:changed", (topics) => (topics.includes("status") || topics.includes("actions")) && fetchLine());
  },
};
