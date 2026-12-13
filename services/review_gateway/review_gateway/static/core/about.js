// The Settings screen (PHONE-CORE 2.3): which version this is, whether the phone keeps it, and Repair.

import { api } from "./api.js";
import { bus } from "./bus.js";
import { el, show } from "./dom.js";
import { confirmSheet } from "./confirm.js";
import { row } from "./kit/row.js";
import { t } from "./labels.js";
import { isLive } from "./live.js";
import { mediaStats } from "./media-cache.js";
import { screenBlock } from "./screen.js";
import { describe, repair } from "./sw-client.js";

const pageVersion = () => document.querySelector('meta[name="rg-version"]').content;

export const settingsLink = () =>
  el("button", { type: "button", class: "settings-link", text: t("core.settings"), hook: "core.settings", onclick: () => (location.hash = "#/settings") });

// The commit of the copy that is running; without a worker, the gateway's own.
async function commit() {
  const saved = await describe(navigator.serviceWorker?.controller);
  if (saved?.commit) return saved.commit;
  const session = await api("/api/session").catch(() => null);
  return session?.commit?.slice(0, 12) || t("core.unknown");
}

async function repairAsked(button) {
  // Without the gateway there is nothing to fetch the app from again. Warn, don't block.
  const reachable = await fetch("/sw.js", { cache: "no-store" }).then(
    (response) => response.ok,
    () => false,
  );
  const ask = { title: t("core.repair_app"), text: t("core.repair_confirm"), confirm: t("core.repair"), hook: "core.repair" };
  if (!reachable && !(await confirmSheet(ask))) return;
  button.disabled = true;
  await repair();
}

// The saved phone pictures (PW-2); nothing when there is no worker to keep them.
const pictureLine = (found) =>
  found &&
  el("p", {
    class: "muted",
    id: "about-pictures",
    text: t("core.pictures_saved", {
      count: found.count,
      mb: (found.bytes / 1e6).toFixed(1),
      days: found.days,
      cap: Math.round(found.capBytes / 1e6),
    }),
  });

// PHONE-UX-20: whether the gateway tells this phone of changes, or the phone asks on its timers.
const liveText = () => t(isLive() ? "core.live_on" : "core.live_off");
bus.on("live:state", () => {
  const line = document.getElementById("about-live");
  if (line) line.textContent = liveText();
});

export async function showSettings(view) {
  const saved = await window.caches?.has(`rg-shell-${pageVersion()}`);
  const pictures = await mediaStats();
  const kept = await navigator.storage?.persisted?.();
  const running = await commit();
  if (!view.alive()) return;
  const button = el("button", { type: "button", class: "wide", text: t("core.repair_app"), hook: "core.repair" });
  button.addEventListener("click", () => repairAsked(button));
  show(
    t("core.settings"),
    true,
    el("h2", { class: "section-title", text: t("core.about") }),
    el("p", { id: "about-version", text: t("core.version", { version: pageVersion(), commit: running.slice(0, 7) }) }),
    el("p", {
      class: "muted",
      text: t(saved ? "core.saved" : "core.not_saved_yet"),
    }),
    el("p", { id: "about-live", class: "muted", text: liveText(), hook: "core.live" }),
    pictureLine(pictures),
    kept
      ? null
      : el("p", {
          class: "muted",
          text: t("core.may_clear"),
        }),
    screenBlock(),
    row({ title: t("core.kit_page"), hook: "core.kit-page", onClick: () => (location.hash = "#/kit") }),
    el("h2", { class: "section-title", text: t("core.repair") }),
    el("p", {
      class: "muted",
      text: t("core.repair_explained"),
    }),
    button,
  );
}
