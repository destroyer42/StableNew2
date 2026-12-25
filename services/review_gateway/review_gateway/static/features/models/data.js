// The model records on this phone. The head ("model_pages") says which reading the PC sent; its pages are read only when a
// screen needs them, and replace the kept copy only when all of them are of that reading.

import { api } from "../../core/api.js";
import { bus } from "../../core/bus.js";
import { refreshSection, section } from "../../core/catalog.js";
import { readSetting, writeSetting } from "../../core/settings.js";

const NAME = "model_pages";
const KEPT = "rg.section.model_pages.copy"; // under the sections' prefix: it goes with them when this phone is unpaired
let held = null; // a phone without room to keep it still shows it

export const head = () => section(NAME);
export const askHead = (maxAgeMs) => refreshSection(NAME, maxAgeMs);
export const kept = () => readSetting(KEPT, null) || held;

bus.on("session:lost", () => {
  held = null;
});

// Why there is no head: "old" (the PC app does not send one), "refused" or "offline".
async function whyNone() {
  try {
    await api(`/api/catalog/${NAME}`);
    return "reading"; // it came just now: the next look has it
  } catch (error) {
    return error.status === 404 ? "old" : error.status ? "refused" : "offline";
  }
}

// {found: {copy, at, models, problems} or null, state: "ready", or why it is not, offline: the pages could not be asked}
export async function newest(maxAgeMs) {
  await askHead(maxAgeMs);
  const now = head();
  const have = kept();
  if (!now) {
    const state = await whyNone();
    return state === "offline" && have ? { found: have, state: "ready", offline: true } : { found: null, state };
  }
  if (!now.body.copy) return have ? { found: have, state: "ready" } : { found: null, state: now.body.state };
  if (have?.copy === now.body.copy) return { found: have, state: "ready", offline: !navigator.onLine };
  const models = [];
  try {
    for (let page = 0; page < now.body.pages; page += 1) {
      const { body } = await api(`/api/catalog/${NAME}/${page}`);
      if (body.copy !== now.body.copy) return { found: have, state: have ? "ready" : "reading" }; // a newer one is on its way
      models.push(...body.models);
    }
  } catch (error) {
    if (have) return { found: have, state: "ready", offline: true };
    return { found: null, state: error.status ? "reading" : "offline" };
  }
  held = { copy: now.body.copy, at: now.published_at, models, problems: now.body.problems, gaps: now.body.gaps };
  writeSetting(KEPT, held);
  return { found: held, state: "ready" };
}
