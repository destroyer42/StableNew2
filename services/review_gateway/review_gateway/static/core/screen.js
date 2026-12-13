// PHONE-UX-05: this phone's real screen numbers, shown under Settings, and how long the last run took to show its
// first picture. Everything is read on the phone: no network call, nothing stored.

import { el, toast, view } from "./dom.js";
import { t } from "./labels.js";

const OPENED = "rg:run-open";
const SHOWN = "rg:first-picture";
const RUN = /^#\/(?:run|triage)\/([^/]+)/;

let run = null; // the run on screen, so its grid and its items are one opening
let waiting = null; // while its first picture is awaited: the pictures that were on screen before it
let firstPicture = null; // ms, for the last run opened

function routed() {
  const opened = RUN.exec(location.hash)?.[1] ?? null;
  if (opened !== run) {
    waiting = opened ? new Set(view.querySelectorAll("img, video")) : null;
    if (opened) {
      firstPicture = null;
      performance.mark(OPENED);
    }
  }
  run = opened;
}

function loaded({ target }) {
  if (!waiting || waiting.has(target) || !target.matches("img, video")) return;
  waiting = null;
  performance.mark(SHOWN);
  firstPicture = Math.round(performance.measure("rg:time-to-first-picture", OPENED, SHOWN).duration);
}

export function watchFirstPicture(bus) {
  bus.on("route:start", routed);
  // Load events do not bubble, so both are heard on the way down.
  view.addEventListener("load", loaded, true);
  view.addEventListener("loadeddata", loaded, true);
  document.addEventListener("visibilitychange", () => document.hidden && (waiting = null)); // a hidden page is not timed
}

// env() cannot be read from a script, so an element wears it and its style is read.
function safeArea(side) {
  const probe = el("div");
  probe.style.paddingTop = `env(safe-area-inset-${side})`;
  document.body.append(probe);
  const size = Math.round(parseFloat(getComputedStyle(probe).paddingTop) || 0);
  probe.remove();
  return size;
}

const installed = () =>
  ["standalone", "fullscreen", "minimal-ui"].some((mode) => window.matchMedia(`(display-mode: ${mode})`).matches);

function facts() {
  return [
    ["size", t("core.screen.size", { width: window.innerWidth, height: window.innerHeight })],
    ["ratio", t("core.screen.ratio", { ratio: Math.round(window.devicePixelRatio * 1000) / 1000 })],
    ["safe", t("core.screen.safe", { top: safeArea("top"), bottom: safeArea("bottom") })],
    ["mode", t(installed() ? "core.screen.installed" : "core.screen.tab")],
    ["picture", firstPicture === null ? t("core.screen.no_picture") : t("core.screen.picture", { ms: firstPicture })],
  ];
}

async function copy(line) {
  try {
    await navigator.clipboard.writeText(line);
    toast(t("core.screen.copied"));
  } catch {
    toast(t("core.screen.not_copied"));
  }
}

export function screenBlock() {
  const found = facts();
  const line = found.map(([, text]) => text).join(" · ");
  return el("div", {}, [
    el("h2", { class: "section-title", text: t("core.screen.title"), hook: "core.screen-title" }),
    ...found.map(([name, text]) => el("p", { class: "muted", text, hook: `core.screen-${name}` })),
    el("button", { type: "button", class: "wide", text: t("core.screen.copy"), hook: "core.screen-copy", onclick: () => copy(line) }),
  ]);
}
