// Hash routes, the render serial, the refresh, and where each list was left.

import { settingsLink } from "./about.js";
import { bus } from "./bus.js";
import { closeSheet, el, show, view } from "./dom.js";
import { t } from "./labels.js";
import { flush } from "./outbox.js";
import { setTriage } from "./store.js";
import { isStream } from "./text.js";

let renderSerial = 0;
const LOADING_MS = 600; // how long a screen may take before it says "Loading…" (a quick one never flashes it)
let section = ""; // the section being looked in, where "back" from one of its runs returns to

// A screen asks its view whether a later route has made it stale.
const viewOf = (serial) => ({ alive: () => serial === renderSerial });
export const setSection = (name) => {
  section = name;
};

// --- scroll position (PHONE-FAST) ---------------------------------------------------------------------------------
// The home, section and run lists come back where they were left. A place is remembered by the entries on screen, so
// it holds when reviewed ones have left the list; the pixel offset is the fallback.

const places = new Map(); // list address -> { y, seen: [[entry id, distance from the top of the window]] }
let listed = null; // the address of the list on screen ("" is home), null for any other view

const listName = (hash) => hash.replace(/^#\/?/, "");
const entries = () => [...view.querySelectorAll("[data-anchor]")];

function savePlace() {
  if (listed === null) return;
  const header = document.getElementById("bar")?.offsetHeight || 0;
  const seen = entries()
    .map((node) => [node.getAttribute("data-anchor"), node.getBoundingClientRect()])
    .filter(([, box]) => box.bottom > header)
    .slice(0, 12)
    .map(([id, box]) => [id, box.top]);
  places.set(listed, { y: window.scrollY, seen });
}

function restorePlace(name) {
  listed = name;
  const place = places.get(name);
  window.scrollTo(0, place ? place.y : 0);
  if (!place) return;
  const present = new Map(entries().map((node) => [node.getAttribute("data-anchor"), node]));
  for (const [id, top] of place.seen) {
    const node = present.get(id);
    if (node) {
      window.scrollBy(0, node.getBoundingClientRect().top - top);
      return;
    }
  }
}

// --- routing ------------------------------------------------------------------------------------------------------

// Where "back" goes from a run or from reviewing it: the grid, else the section it was opened from, else home.
export function leaving(runId, fromTriage = true) {
  if (fromTriage && !isStream(runId)) return `#/run/${encodeURIComponent(runId)}`;
  const name = runId.startsWith("all:") ? runId.slice(4) : runId === "all" ? "" : section;
  return name ? `#/section/${name}` : "#/";
}

// --- the route table ----------------------------------------------------------------------------------------------
// A feature's route is {pattern: "#/page/word/:name/:optional?", render(params, view), accepts?(params), list?: true
// (the scroll place is kept), refresh?(params, view) (false: leave the scroll alone), live?(params) (the live update
// topics that refresh it at once, PHONE-UX-20), back?(params), returns?: true
// (back to wherever it was opened from), tab?: the tab it belongs to ("review" if not said), follows?: true (the tab
// of the screen it was opened from instead)}. A word in a pattern must be in the address, so a feature can own a page under
// another's. The most particular pattern wins; the same pattern registered again replaces the earlier one. "#/" is
// home, and whatever matches nothing shows it.

const routes = new Map(); // pattern -> entry
// A tab's own screen: "back" from a screen that names no other way returns to the one it was opened from.
const TAB_ROOTS = new Set(["#/lanes", "#/create", "#/queue", "#/rate", "#/more"]);
let current = ""; // the address on screen
let previous = ""; // and the one before it
// PHONE-UX-06: the addresses that led here, a tab's own screen first. Going to one of them again is going back to it.
let trail = [];
const TRAIL_MAX = 30;

const pageOf = (hash) => hash.split("/")[1] || "";

function walked(hash) {
  const at = trail.lastIndexOf(hash);
  if (!pageOf(hash) || TAB_ROOTS.has(hash)) trail = [hash];
  else if (at >= 0) trail.length = at + 1;
  else trail = [...trail.slice(1 - TRAIL_MAX), hash];
}

// The screen this one was opened from: the last one on the way here that is another page's. None for a link into it.
const openedFrom = (hash) => trail.findLast((one) => pageOf(one) !== pageOf(hash));

// PHONE-UX-25: a route whose feature is not loaded yet is a stand-in (``lazy``); the loader brings the feature in first.
let loading = async () => {};
export const setLoading = (fn) => {
  loading = fn;
};

export function register(entry) {
  const [, page, ...parts] = entry.pattern.split("/");
  routes.set(entry.pattern, { ...entry, page, parts: parts.filter(Boolean) });
}

function read(entry, values) {
  const params = {};
  let score = 0;
  for (const [position, part] of entry.parts.entries()) {
    const value = values[position];
    if (!part.startsWith(":")) {
      if (value !== part) return null;
      score += 100;
      continue;
    }
    const optional = part.endsWith("?");
    if (value) {
      params[part.slice(1, optional ? -1 : undefined)] = value;
      score += 1;
    } else if (!optional) return null;
  }
  return entry.accepts && !entry.accepts(params) ? null : { entry, params, score };
}

function match(hash) {
  const [, page = "", ...values] = hash.split("/");
  let best = null;
  for (const entry of routes.values()) {
    const found = entry.page === page ? read(entry, values) : null;
    if (found && (!best || found.score >= best.score)) best = found;
  }
  return best;
}

// The tab of the screen at ``hash``, the one being looked at. A screen that ``follows`` belongs to the tab of the screen
// it was opened from.
export function tabOf(hash) {
  const own = match(hash)?.entry;
  const from = own?.follows ? trail.findLast((one) => match(one) && !match(one).entry.follows) : undefined;
  return (from === undefined ? own : match(from).entry)?.tab || "review";
}

// ``returns``: back goes to the screen it was opened from, and only a link into it falls back on ``back``.
export const backTarget = () => {
  const found = match(location.hash);
  const from = found?.entry.returns ? openedFrom(location.hash) : undefined;
  return from ?? (found?.entry.back?.(found.params) || (TAB_ROOTS.has(previous) ? previous : "#/"));
};

export async function route() {
  const serial = ++renderSerial;
  const [, page] = location.hash.split("/");
  const name = listName(location.hash);
  if (location.hash !== current) [previous, current] = [current, location.hash];
  walked(location.hash);
  savePlace();
  listed = null;
  setTriage(null);
  bus.emit("route:start");
  closeSheet();
  let found = match(location.hash) || match("#/");
  // PHONE-START-HANG: a screen that has not drawn anything yet says it is loading, instead of the old one standing in.
  const old = view.firstElementChild;
  const waiting = setTimeout(() => {
    if (serial !== renderSerial || view.firstElementChild !== old) return;
    const heading = { create: "core.tab.create", queue: "core.tab.queue", more: "core.tab.more" }[found.entry.tab];
    show(t(heading || "core.review"), Boolean(page), el("p", { class: "muted", text: t("core.loading"), hook: "core.loading" }));
  }, LOADING_MS);
  try {
    await loading(found.entry); // its feature, and what its tab asks of other features
    if (serial !== renderSerial) return;
    found = match(location.hash) || match("#/");
    const { entry, params } = found;
    await entry.render(params, viewOf(serial));
    const isList = !page || entry.list;
    if (isList && serial === renderSerial) restorePlace(name);
  } catch (error) {
    if (serial !== renderSerial) return;
    if (error.status === 401) bus.emit("session:lost");
    else if (error.status === 403) show(t("core.review"), false, el("p", { text: t("core.not_allowed"), hook: "core.not-allowed" }));
    else
      show(
        t("core.review"),
        Boolean(page),
        el("p", { class: "error", text: t(error.offline ? "core.offline" : "core.unreachable"), hook: "core.unreachable" }),
        el("button", { type: "button", text: t("core.try_again"), onclick: route, hook: "core.try-again" }),
        settingsLink(), // Repair stays reachable when nothing else loads
      );
  } finally {
    clearTimeout(waiting);
  }
}

export async function refresh() {
  if (document.hidden) return;
  flush();
  if (view.querySelector(".pair")) return;
  bus.emit("app:refresh");
  await redraw(match(location.hash));
}

// PHONE-UX-20: the gateway says these changed. Only a screen that shows one of them is read again. A topic without its
// name stands for every one of its kind.
export async function refreshFor(topics) {
  if (topics.includes("catalog")) return refresh(); // any of the PC's lists: every feature looks at its own
  if (document.hidden || view.querySelector(".pair")) return;
  const found = match(location.hash);
  const shown = found?.entry.live?.(found.params) || [];
  if (shown.some((topic) => topics.some((told) => topic === told || topic.startsWith(`${told}/`)))) await redraw(found);
}

async function redraw(found) {
  const serial = renderSerial;
  let scroll = window.scrollY;
  const follow = () => (scroll = window.scrollY); // scrolled on while the gateway was asked: that place is kept
  window.addEventListener("scroll", follow, { passive: true });
  try {
    if (found?.entry.refresh && (await found.entry.refresh(found.params, viewOf(serial))) !== false) {
      window.scrollTo(0, scroll);
    }
  } catch (error) {
    if (error.status === 401) bus.emit("session:lost");
  } finally {
    window.removeEventListener("scroll", follow);
  }
}
