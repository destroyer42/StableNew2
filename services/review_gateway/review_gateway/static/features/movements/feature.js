// PHONE-MOTION PM-2: Create > Movements. The PC lists its harvested clips (and the ones marked good for motion driving) as
// the "motions" section, with a small looping preview of each kept on the gateway. This feature draws them as a grid and,
// for one, full screen. It sends nothing to the PC. Until the PC has published the section (an older PC or gateway), Create
// is as before and there is no card.

import { refreshSection } from "../../core/catalog.js";
import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { movementsCard, refreshMovements, showMovements } from "./grid.js";
import { ID, NAME } from "./model.js";
import { showMovement } from "./viewer.js";

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(NAME);
}

export default {
  id: "movements",
  order: 71, // its card comes after Prompt packs' (69) and the one at 70
  routes: [
    { pattern: "#/create/movements", tab: "create", render: (params, view) => showMovements(view), refresh: refreshMovements, back: () => "#/create" },
    {
      pattern: "#/create/movement/:id",
      tab: "create",
      accepts: ({ id }) => ID.test(decodeURIComponent(id)),
      render: ({ id }, view) => showMovement(decodeURIComponent(id), view),
      refresh: () => false, // the clip on screen keeps playing
      back: () => "#/create/movements",
    },
  ],
  start({ bus, slots }) {
    slots.contribute("create.cards", movementsCard);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
    bus.on("catalog:changed", (name) => {
      if (name === NAME && ["#/create", "#/create/movements"].includes(location.hash)) route();
    });
  },
};
