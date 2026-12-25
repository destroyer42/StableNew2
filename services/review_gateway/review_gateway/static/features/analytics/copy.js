// The Analytics page's copy on this phone. The head ("analytics") is small and says which export the PC sent; its pages
// are read only when the screen is opened, and replace the kept copy only when all of them are of that export.

import { api } from "../../core/api.js";
import { bus } from "../../core/bus.js";
import { refreshSection, section } from "../../core/catalog.js";
import { readSetting, writeSetting } from "../../core/settings.js";

const NAME = "analytics";
const KEPT = "rg.section.analytics.copy"; // under the sections' prefix: it goes with them when this phone is unpaired
let held = null; // a phone without room to keep it still shows it

export const head = () => section(NAME);
export const askHead = () => refreshSection(NAME);
export const kept = () => readSetting(KEPT, null) || held;

bus.on("session:lost", () => {
  held = null;
});

// The newest whole copy there is: {copy, at, lists: {name: rows}}, or null.
export async function newest() {
  await askHead();
  const now = head();
  const have = kept();
  if (!now?.body.pages || have?.copy === now.body.copy) return have;
  const lists = {};
  for (let page = 0; page < now.body.pages; page += 1) {
    const { body } = await api(`/api/catalog/${NAME}/${page}`);
    if (body.copy !== now.body.copy) return have; // the PC is sending a newer one: the next opening reads it
    for (const { name, rows } of body.lists || []) (lists[name] ||= []).push(...rows);
  }
  held = { copy: now.body.copy, at: now.published_at, lists };
  writeSetting(KEPT, held);
  return held;
}
