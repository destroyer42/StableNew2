// PHONE-CONTROL P3: run a pack from the Create tab. The PC publishes its packs ("packs", then "pack/<id>" pages with
// each row in full) and the run's settings; the pack screen picks rows, edits a row's words for this run only and asks
// the PC, which compiles and queues. Until the PC has published its packs, Create is as before.

import { refreshSection } from "../../core/catalog.js";
import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { packsCard, showPack } from "./packs.js";

async function sync() {
  await loadScopes();
  if (!canQueue()) return;
  await refreshSection("packs");
  refreshSection("settings"); // the run's settings, kept for the screen with the PC away
}

export default {
  id: "create",
  order: 62,
  routes: [
    {
      pattern: "#/create/pack/:id",
      tab: "create",
      accepts: ({ id }) => /^[0-9a-f]{16}$/.test(id),
      render: (params, view) => showPack(params.id, view),
      back: () => "#/create",
    },
  ],
  start({ bus, slots }) {
    slots.contribute("create.cards", packsCard);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
    bus.on("catalog:changed", (name) => {
      if (name === "packs" && location.hash === "#/create") route();
    });
  },
};
