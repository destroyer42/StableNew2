// PHONE-UX-21B: the phone's start. Home is drawn at once from the lists saved last time, then the one call
// (GET /api/start) brings the session, the home lists, the PC's state, the catalog and its sections, and the reads
// that would have asked for each take their answer from it (core/prime.js). A gateway without /api/start answers 404
// and every read asks for itself, as before.

import { api } from "./api.js";
import { section } from "./catalog.js";
import { START_SECTIONS } from "./contract.js";
import { addressOf, holdPage } from "./pages.js";
import { beginStart, prime } from "./prime.js";
import { heldScopes, setScopes } from "./session.js";
import { readSetting, writeSetting } from "./settings.js";

export const LOST = "lost"; // what startUp resolves to when the gateway says this phone is not paired
const SAVED_KEY = "rg.start"; // {address, sections, status, scopes}: what the last start brought
const SEEN_KEY = "rg.seen"; // the home screen's: section -> when this phone last opened it
const LISTS = 500; // the size of the page the home screen reads (the gateway's bound)
// PHONE-START-HANG: how long the start call may take before the reads stop waiting for it and ask for themselves.
// Shorter than a read's own limit (core/api.js): the gateway answers it in well under a second, and every tab waits
// behind it.
export const START_MS = 6000;
const FIRST_RUNS = 1; // the call's own first page of runs: no screen of home asks for it

const homeAddress = () => addressOf("/api/sections", { ...readSetting(SEEN_KEY, {}), groups: "1" }, LISTS);
const withoutClock = (status) => (status ? { ...status, now: undefined } : null);

// Before the first screen: what was saved is held as if it had just been read, so home draws without asking.
export function useSaved() {
  const saved = readSetting(SAVED_KEY, null);
  if (!saved?.sections || saved.address !== homeAddress()) return null;
  holdPage(saved.address, saved.sections);
  prime(saved.address, { unchanged: true });
  if (saved.status) prime("/api/status", saved.status);
  if (Array.isArray(saved.scopes)) setScopes(saved.scopes);
  return saved;
}

function hold(data, saved) {
  const address = homeAddress();
  if (data.session) prime("/api/session", data.session);
  if (data.status) prime("/api/status", data.status);
  if (data.catalog) prime("/api/catalog", data.catalog);
  if (data.controls) {
    for (const name of START_SECTIONS) prime(`/api/catalog/${name}`, data.controls[name] ?? { $missing: 404 });
  }
  if (data.sections) prime(address, data.sections);
  const full = data.sections && !data.sections.unchanged ? data.sections : saved?.sections;
  if (full) {
    writeSetting(SAVED_KEY, {
      address,
      sections: full,
      status: data.status,
      scopes: data.session?.scopes || [],
    });
  }
}

// The one call. Resolves to LOST, or to whether what home drew from the saved lists is out of date (and so is drawn again).
export function startUp(saved) {
  const query = new URLSearchParams({ ...readSetting(SEEN_KEY, {}), groups: "1", limit: String(FIRST_RUNS) });
  if (saved?.sections?.version) query.set("sections_version", saved.sections.version);
  const controls = START_SECTIONS.map((name) => [name, section(name)?.revision])
    .filter(([, revision]) => revision)
    .map(([name, revision]) => `${name}:${revision}`);
  if (controls.length) query.set("controls", controls.join(","));
  const going = api(`/api/start?${query}`, undefined, { limit: START_MS }).then(
    (data) => {
      const grants = heldScopes();
      hold(data, saved);
      if (data.session) setScopes(data.session.scopes || []);
      return Boolean(
        saved &&
          (!data.sections?.unchanged ||
            JSON.stringify(withoutClock(data.status)) !== JSON.stringify(withoutClock(saved.status)) ||
            JSON.stringify(grants) !== JSON.stringify(data.session?.scopes || [])),
      );
    },
    (error) => {
      // Not paired (or revoked): home was drawn from the saved lists, which api() has just forgotten; main.js sends the
      // phone to pairing once the features (and so the pairing screen) are in place.
      // Only a 404 means an older gateway; every other failure leaves each read to ask for itself.
      return error?.status === 401 ? LOST : false;
    },
  );
  return beginStart(going);
}
