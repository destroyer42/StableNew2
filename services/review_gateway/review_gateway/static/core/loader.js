// PHONE-UX-25: the one loader. A feature's code is imported on the first use of a route, a tab or a slot it names.
// The server reads what each feature names from its own files (static_files.py describe_features) and writes it into
// the page, so the core knows it before any feature's code is loaded.

import { bus } from "./bus.js";
import { register, setLoading } from "./router.js";
import { slots } from "./slots.js";

// Slots the core asks on any screen: their fillers are in place at start.
const EVERYWHERE = ["nav.tabs", "items.overlay"];
// Slots the core asks on one tab's screens only.
const BY_TAB = { "create.cards": "create", "more.rows": "more", "queue.rows": "queue" };
// A feature that listens for one of these is there from the start: the event would be lost before it is loaded.
const EAGER_TOPICS = ["session:lost", "action:asked", "outbox:sent"];
// What "the Needs you strip" and the like are filled from is the start-up answer, so they never pull code in.
// Time to draw the first screen before the rest of the chain is fetched.
const AFTER_DRAW_MS = 1500;
const PASSIVE = new Set(["home.prepare"]);

const manifest = () => JSON.parse(document.querySelector('meta[name="rg-manifest"]').content);

export function createLoader() {
  const features = manifest().sort((a, b) => a.order - b.order);
  const byId = new Map(features.map((feature) => [feature.id, feature]));
  const loaded = new Map(); // id -> promise of the entry
  let appStarted = false;
  bus.on("app:started", () => (appStarted = true));

  // A feature that comes after "app:started" is still told of it, once, as one that came at start would have been.
  const busFor = () => ({
    ...bus,
    on: (topic, fn) => {
      bus.on(topic, fn);
      if (topic === "app:started" && appStarted) fn();
    },
  });
  const slotsFor = (order) => ({ ...slots, contribute: (name, fn) => slots.contribute(name, fn, order) });

  const fillers = (slot) => (PASSIVE.has(slot) ? [] : features.filter((feature) => feature.fills.includes(slot)));
  const owner = (pattern) => features.find((feature) => feature.routes.some(([one]) => one === pattern));

  // The features that come with these: who fills what each asks, ``depth`` steps down (no limit: the whole chain).
  function plan(wanted, depth = Infinity) {
    const chosen = new Map();
    const add = (feature, left) => {
      if (chosen.has(feature.id) && chosen.get(feature.id) >= left) return;
      chosen.set(feature.id, left);
      if (left > 0) for (const slot of feature.asks) fillers(slot).forEach((one) => add(one, left - 1));
    };
    wanted.forEach((feature) => add(feature, depth));
    return [...chosen.keys()].map((id) => byId.get(id));
  }

  async function enter(feature) {
    const module = await import(`../features/${feature.id}/feature.js`);
    const entry = module.default;
    for (const route of entry.routes || []) register(route);
    entry.start?.({ bus: busFor(), slots: slotsFor(entry.order) });
    return entry;
  }

  function load(feature) {
    if (!loaded.has(feature.id)) {
      const entering = enter(feature);
      loaded.set(feature.id, entering);
      entering.catch(() => loaded.delete(feature.id)); // a failed load is tried again on the next use
    }
    return loaded.get(feature.id);
  }

  // Before the screen: the feature and what it asks while it draws. What those ask in turn is what a tap on the screen
  // may ask, so it follows once the screen is up (and is already stored on the phone by the service worker).
  const loadAll = (wanted, depth) => Promise.all(plan(wanted, depth).map(load));
  const forTab = (tab) => Object.entries(BY_TAB).filter(([, one]) => one === tab).flatMap(([slot]) => fillers(slot));
  const later = () =>
    setTimeout(() => loadAll(features.filter((feature) => loaded.has(feature.id))).catch(() => {}), AFTER_DRAW_MS);

  return {
    // The routes of every feature are known at once; a feature's own entries replace these when it is loaded.
    registerStubs() {
      for (const feature of features) {
        for (const [pattern, tab] of feature.routes) {
          register({ pattern, tab, lazy: true, render: async () => {} });
        }
      }
    },
    // The route about to be drawn: its feature, those that fill what its tab asks, and what they ask while drawing.
    async ensure(entry) {
      const home = owner(entry.pattern);
      await loadAll([...(home ? [home] : []), ...forTab(entry.tab || "review")], 1);
      later();
    },
    async start() {
      const eager = features.filter((feature) => feature.on.some((topic) => EAGER_TOPICS.includes(topic)));
      await loadAll([...EVERYWHERE.flatMap(fillers), ...eager], 0);
    },
  };
}

export const wire = (loader) => setLoading((entry) => loader.ensure(entry));
