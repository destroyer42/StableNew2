// PHONE-UX-25: the one loader. A feature's code is imported on the first use of a route, a tab or a slot it names.
// The server reads what each feature names from its own files (static_files.py describe_features) and writes it into
// the page, so the core knows it before any feature's code is loaded.

import { bus } from "./bus.js";
import { register, setLoading } from "./router.js";
import { keepSections } from "./sections.js";
import { slots } from "./slots.js";

// Slots the core asks on any screen: their fillers are in place at start.
const EVERYWHERE = ["nav.tabs", "items.overlay"];
// Slots the core asks on one tab's screens only.
const BY_TAB = { "create.cards": "create", "more.rows": "more", "queue.rows": "queue" };
// A feature that listens for one of these is there from the start: it does work of its own then, and an event would be
// lost before it is loaded. One that only wants its catalog sections kept fresh names them instead (sections.js).
const EAGER_TOPICS = ["session:lost", "action:asked", "outbox:sent", "app:started", "app:refresh"];
// An action the person takes, told to whoever listens: a feature that is not loaded yet is brought in and told, once.
// (The state topics - "route:start", "app:refresh", "items:changed" and the like - never pull code in.)
const WAKING = new Set([
  "decision:held",
  "decision:undone",
  "item:restored",
  "item:tools",
  "item:suggest",
  "clip:reopen",
  "tags:wanted",
  "grid:wanted",
  "rework:closed",
  "fixes:run",
  "batch:cancel",
  "form:apply",
  "form:applied",
  "follow:open",
  "upload:wanted",
]);
// What "the Needs you strip" and the like are filled from is the start-up answer, so they never pull code in.
const PASSIVE = new Set(["home.prepare"]);

const manifest = () => JSON.parse(document.querySelector('meta[name="rg-manifest"]').content);

export function createLoader() {
  const features = manifest().sort((a, b) => a.order - b.order);
  const byId = new Map(features.map((feature) => [feature.id, feature]));
  const loaded = new Map(); // id -> promise of the entry
  const started = new Set(); // ids whose start() has run
  const heard = new Map(); // id -> [topic, handler] it subscribed with
  let appStarted = false;
  bus.on("app:started", () => (appStarted = true));

  // A feature that comes after "app:started" is still told of it, once, as one that came at start would have been.
  const busFor = (id) => ({
    ...bus,
    on: (topic, fn) => {
      bus.on(topic, fn);
      heard.get(id).push([topic, fn]);
      if (topic === "app:started" && appStarted) fn();
    },
  });
  const slotsFor = (order) => ({ ...slots, contribute: (name, fn) => slots.contribute(name, fn, order) });

  // Who answers an ask, "slot" or "slot@place": a feature that names no place of that slot answers for all of them.
  const answers = (feature, slot, place) =>
    feature.fills.includes(slot) && (!place || !feature.serves[slot] || feature.serves[slot].includes(place));
  const fillers = (ask) => {
    const [slot, place] = ask.split("@");
    return PASSIVE.has(slot) ? [] : features.filter((feature) => answers(feature, slot, place));
  };
  const owner = (pattern) => features.find((feature) => feature.routes.some(([one]) => one === pattern));

  // The features that come with these: who answers what each asks, and so on down the chain. One that comes for a slot
  // it has a ``via`` for asks only that; one that comes for more than one reason asks for each of them.
  function plan(wanted) {
    const seen = new Set();
    const chosen = new Set();
    const add = (feature, slot) => {
      const narrow = feature.via[slot];
      const why = `${feature.id} ${narrow ? slot : ""}`;
      if (seen.has(why)) return;
      seen.add(why);
      chosen.add(feature);
      for (const ask of narrow || feature.asks) fillers(ask).forEach((one) => add(one, ask.split("@")[0]));
    };
    wanted.forEach(([feature, slot]) => add(feature, slot));
    return [...chosen];
  }

  async function enter(feature) {
    const module = await import(`../features/${feature.id}/feature.js`);
    const entry = module.default;
    for (const route of entry.routes || []) register(route);
    heard.set(feature.id, []);
    entry.start?.({ bus: busFor(feature.id), slots: slotsFor(entry.order) });
    started.add(feature.id);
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

  // Before the screen: the feature, those that fill what its tab asks, and the whole chain of what each of them asks,
  // so no slot is empty when the screen is drawn or tapped. What no screen on the way asks stays unloaded.
  const loadAll = (wanted) => Promise.all(plan(wanted).map(load));
  const forSlot = (slot) => fillers(slot).map((feature) => [feature, slot]);
  const forTab = (tab) => Object.entries(BY_TAB).filter(([, one]) => one === tab).flatMap(([slot]) => forSlot(slot));

  // An action told to a feature that is not loaded: load it (and what it asks), then hand it the action it missed.
  function wake() {
    const emit = bus.emit;
    bus.emit = (topic, ...values) => {
      emit(topic, ...values);
      if (!WAKING.has(topic)) return;
      const asleep = features.filter((feature) => !started.has(feature.id) && feature.on.includes(topic));
      if (!asleep.length) return;
      loadAll(asleep.map((feature) => [feature]))
        .then(() =>
          asleep.forEach((feature) =>
            heard
              .get(feature.id)
              .filter(([one]) => one === topic)
              .forEach(([, fn]) => fn(...values)),
          ),
        )
        .catch(() => {});
    };
  }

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
      await loadAll([...(home ? [[home]] : []), ...forTab(entry.tab || "review")]);
    },
    // Those that listen come alone: what they ask is brought in with the screen that draws them.
    async start() {
      wake();
      keepSections(features);
      const eager = features.filter((feature) => feature.on.some((topic) => EAGER_TOPICS.includes(topic)));
      await Promise.all([...new Set([...EVERYWHERE.flatMap(fillers), ...eager])].map(load));
    },
  };
}

export const wire = (loader) => setLoading((entry) => loader.ensure(entry));
