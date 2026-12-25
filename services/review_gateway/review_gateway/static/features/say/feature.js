// PHONE-AI-SAY: "Say what you want" on a picture's or clip's action sheets and in the item screen's More panel.

import { refreshSection } from "../../core/catalog.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { fillForm, ownWords, sayButton } from "./say.js";

async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection("assist");
}

export default {
  id: "say",
  order: 88,
  serves: ["item.tools@rework", "item.tools@clip", "item.tools@continue", "item.tools@again", "item.tools@storyboard", "form.tools@item"],
  start({ bus, slots: hooks }) {
    hooks.contribute("item.tools", sayButton);
    hooks.contribute("form.tools", fillForm);
    hooks.contribute("words.tools", ownWords);
    // The sheets are drawn from the PC's kept "assist" section, so it is fetched before one is opened.
    hooks.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
