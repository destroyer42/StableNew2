// PHONE-UX-17C: the run and the item the owner was last looking at in review, kept on this phone, so that "Continue" on
// Review home can go back there. The triage writes it; the end of a run forgets it.

import { readSetting, writeSetting } from "./settings.js";
import { currentFilter, setFilter } from "./store.js";
import { runName } from "./text.js";

const PLACE_KEY = "rg.review.place";

// The name is kept too: a batch's is known only once its section has been read.
export const notePlace = (run, item) => writeSetting(PLACE_KEY, { run, item, name: runName(run), filter: currentFilter() });

export const forgetPlace = () => writeSetting(PLACE_KEY, null);

export function lastPlace() {
  const place = readSetting(PLACE_KEY, null);
  return place && typeof place.run === "string" && typeof place.item === "string" ? place : null;
}

export function openPlace({ run, item, filter }) {
  setFilter(filter === "all" ? "all" : "todo");
  location.hash = `#/triage/${encodeURIComponent(run)}/${item}`;
}
