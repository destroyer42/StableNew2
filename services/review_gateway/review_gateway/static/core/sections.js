// PHONE-START-SPLIT: the catalog sections the features name in their entries ("sections" in feature.js), read here so that
// no feature is loaded only to keep its lists fresh. The server writes the names into the page (static_files.py).
//   "engines"            read again at most once a minute
//   "backend_status@30"  read again at most once in 30 seconds
//   "recipes/*"          with the further pages its body counts ("recipes/1", "recipes/2" ...)

import { bus } from "./bus.js";
import { refreshSection, section } from "./catalog.js";
import { canQueue, loadScopes } from "./session.js";
import { slots } from "./slots.js";

const NAMED = /^([a-z0-9_]+)(\/\*)?(?:@(\d+))?$/;
const SECONDS = 60;

// Each name once: {name, paged, age}, with the shortest age anybody asks for.
export function sectionsOf(features) {
  const found = new Map();
  for (const text of features.flatMap((feature) => feature.sections || [])) {
    const [, name, pages, seconds] = NAMED.exec(text);
    const one = found.get(name) || { name, paged: false, age: Infinity };
    one.paged ||= Boolean(pages);
    one.age = Math.min(one.age, Number(seconds || SECONDS) * 1000);
    found.set(name, one);
  }
  return [...found.values()];
}

async function read({ name, paged, age }) {
  const before = section(name)?.revision;
  await refreshSection(name, age);
  if (!paged) return;
  const kept = section(name);
  const pages = Array.from({ length: Math.max(0, (kept?.body?.pages || 1) - 1) }, (_, at) => `${name}/${at + 1}`);
  await Promise.all(pages.map((page) => refreshSection(page, kept.revision === before ? age : 0)));
}

// When the app starts, on every refresh, and on home: the first screen after pairing, when "app:started" has passed.
// Nothing waits for the answers. The gateway gives sections only to a phone with the queue grant.
export function keepSections(features) {
  const wanted = sectionsOf(features);
  const readAll = async () => {
    await loadScopes();
    if (canQueue()) await Promise.all(wanted.map(read));
  };
  slots.contribute("home.prepare", () => void readAll());
  bus.on("app:started", readAll);
  bus.on("app:refresh", readAll);
}
