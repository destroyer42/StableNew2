// StableNew phone review: start-up. Everything from the server is put on screen as text (textContent), never as
// markup.

import { showSettings } from "./about.js";
import { bus } from "./bus.js";
import { back, banner, view } from "./dom.js";
import { openDownloads } from "./downloads.js";
import { showKit } from "./kit/page.js";
import { createLoader, wire } from "./loader.js";
import { t } from "./labels.js";
import { pace, startLive } from "./live.js";
import { sendLimits } from "./media-cache.js";
import { buildTabs, registerTabScreens } from "./nav.js";
import { followTaps, renewAtStart } from "./notify.js";
import { OLD_LISTS } from "./outbox-move.js";
import { openOutbox } from "./outbox-store.js";
import { flush, releaseHeld } from "./outbox.js";
import { applyPrefs } from "./prefs.js";
import { backTarget, refresh, refreshFor, register, route } from "./router.js";
import { watchFirstPicture } from "./screen.js";
import { goBack } from "./select.js";
import { showBadges, startChip } from "./unsent.js";
import { LOST, startUp, useSaved } from "./start.js";
import { applyUpdate, onUpdate, register as registerWorker } from "./sw-client.js";
import { countControls } from "./usecount.js";

const REFRESH_MS = 20000;
const FELL_MS = 1000;
// The server describes the features it has (static_files.py); core/loader.js brings each one in on first use.
const loader = createLoader();
wire(loader);

// PHONE-CORE 2.3: the app is saved on the phone, and a new version is offered, never forced. This comes before the
// features, so a version in which one of them is broken can still be replaced.
function keepSaved() {
  onUpdate((found) => {
    const name = found?.commit ? ` · ${found.commit.slice(0, 7)}` : "";
    const take = async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      button.previousSibling.textContent = t("core.updating");
      // What is still held for Undo is sent now, as on leaving the page.
      if (!(await applyUpdate(releaseHeld()))) banner(t("core.update_failed"), t("core.reload"), take);
    };
    banner(t("core.update_available", { name }), t("core.reload"), take);
  });
  registerWorker().catch((error) => console.warn("the app is not stored on this phone", error));
  sendLimits();
}

// The core and what every screen asks are in place before the first screen; a route's feature loads when it is first
// drawn. If one cannot be loaded, the page keeps its fallback text.
async function start() {
  followTaps(); // PHONE-NOTIFY: first, or a tap on a notification while the app starts is lost
  applyPrefs();
  countControls(); // CONTROL-USE-COUNT: names and counts only
  keepSaved();
  await openOutbox(); // PHONE-UX-23: what waits on the phone, before any list is drawn
  openDownloads(); // PHONE-UX-24: nothing waits for it
  const going = startUp(useSaved()); // PHONE-UX-21B: home from the saved lists, the one call on its way
  watchFirstPicture(bus);
  register({ pattern: "#/settings", tab: "more", render: (params, view) => showSettings(view) });
  register({ pattern: "#/kit", tab: "more", back: () => "#/settings", render: () => showKit() });
  registerTabScreens();
  loader.registerStubs(); // every route opens from a link; its feature loads when the route is first drawn
  await loader.start(); // what the core asks on every screen: the tab bar, the unsent overlay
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
  renewAtStart(); // PHONE-NOTIFY: nothing waits for it
}

start();
