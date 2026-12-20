// StableNew phone review: start-up. Everything from the server is put on screen as text (textContent), never as
// markup.

import { showSettings } from "./about.js";
import { bus } from "./bus.js";
import { back, banner, view } from "./dom.js";
import { showKit } from "./kit/page.js";
import { t } from "./labels.js";
import { pace, startLive } from "./live.js";
import { sendLimits } from "./media-cache.js";
import { buildTabs, registerTabScreens } from "./nav.js";
import { OLD_LISTS } from "./outbox-move.js";
import { openOutbox } from "./outbox-store.js";
import { flush, releaseHeld } from "./outbox.js";
import { applyPrefs } from "./prefs.js";
import { backTarget, refresh, refreshFor, register, route } from "./router.js";
import { watchFirstPicture } from "./screen.js";
import { goBack } from "./select.js";
import { slots } from "./slots.js";
import { showBadges, startChip } from "./unsent.js";
import { LOST, startUp, useSaved } from "./start.js";
import { applyUpdate, onUpdate, register as registerWorker } from "./sw-client.js";

const REFRESH_MS = 20000;
const FELL_MS = 1000;
// What a feature is handed to register itself with. Everything else it imports from core/.
const core = Object.freeze({ bus, slots });

// The server names the features it has (static_files.py); each is a directory with a feature.js.
async function loadFeatures() {
  const names = document.querySelector('meta[name="rg-features"]').content.split(",").filter(Boolean);
  const loaded = await Promise.all(names.map((name) => import(`../features/${name}/feature.js`)));
  return loaded.map((module) => module.default).sort((a, b) => a.order - b.order);
}

// PHONE-CORE 2.3: the app is saved on the phone, and a new version is offered, never forced. This comes before the
// features, so a version in which one of them is broken can still be replaced.
function keepSaved() {
  onUpdate((found) => {
    const name = found?.commit ? ` · ${found.commit.slice(0, 7)}` : "";
    banner(t("core.update_available", { name }), t("core.reload"), () => {
      releaseHeld(); // what is still held for Undo is sent now, as on leaving the page
      applyUpdate();
    });
  });
  registerWorker().catch((error) => console.warn("the app is not stored on this phone", error));
  sendLimits();
}

// Every feature is in place before the first screen. If one cannot be loaded, the page keeps its fallback text.
async function start() {
  applyPrefs();
  keepSaved();
  await openOutbox(); // PHONE-UX-23: what waits on the phone, before any list is drawn
  const going = startUp(useSaved()); // PHONE-UX-21B: home from the saved lists, the one call on its way
  watchFirstPicture(bus);
  register({ pattern: "#/settings", tab: "more", render: (params, view) => showSettings(view) });
  register({ pattern: "#/kit", tab: "more", back: () => "#/settings", render: () => showKit() });
  registerTabScreens();
  for (const feature of await loadFeatures()) {
    for (const entry of feature.routes || []) register(entry);
    feature.start?.(core);
  }
  buildTabs();

  back.addEventListener("click", () => goBack() || (location.hash = backTarget())); // selecting ends first
  window.addEventListener("hashchange", route);
  window.addEventListener("online", () => flush());
  window.addEventListener("storage", (event) => {
    if (event.key && !OLD_LISTS.includes(event.key)) return; // only a tab without IndexedDB still writes those
    showBadges();
    flush();
  });
  startChip();
  document.addEventListener("visibilitychange", refresh);
  document.addEventListener("visibilitychange", () => document.hidden && releaseHeld());
  window.addEventListener("pagehide", releaseHeld);
  let refreshed = 0;
  bus.on("app:refresh", () => (refreshed = Date.now()));
  // Half a step early, so a tick that comes a little soon still counts.
  setInterval(() => Date.now() - refreshed > pace(REFRESH_MS, refreshed) - REFRESH_MS / 2 && refresh(), REFRESH_MS);
  bus.on("live:changed", refreshFor);
  // It fell: whatever it did not tell is asked for. Not at once: a reload ends the stream too, and the answers to a page
  // on its way out are lost, a renewed cookie among them.
  bus.on("live:state", (on) => on || setTimeout(refresh, FELL_MS));

  if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  view.replaceChildren(); // the page's fallback text goes once the modules have loaded
  showBadges();
  flush();
  const drawn = route();
  bus.emit("app:started");
  await drawn;
  const started = await going;
  if (started === LOST) bus.emit("session:lost"); // not paired: home was drawn from saved lists
  else if (started) refresh(); // what was drawn from the saved lists is out of date
  startLive();
}

start();
