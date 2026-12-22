// PHONE-UX-19B: what the owner sets for this phone under Settings. Kept on this phone; nothing is sent to the PC.

import { readSetting, writeSetting } from "./settings.js";

const TEXT = "rg.pref.text";
const SAVER = "rg.pref.saver";
const AUTOPLAY = "rg.pref.autoplay";
const UNDO = "rg.pref.undo";
const LEFT = "rg.pref.left";
const VIBRATE = "rg.pref.vibrate";

// The root's size: every type size and space is in rem. Tap targets are in px (core.css), so they stay as they are and
// the picture keeps its room.
const SCALES = { normal: "100%", large: "112.5%", largest: "125%" };
export const TEXT_STEPS = Object.keys(SCALES);

export const textStep = () => {
  const kept = readSetting(TEXT, "normal");
  return TEXT_STEPS.includes(kept) ? kept : "normal";
};
// What the page as a whole shows of the settings: at start-up, and when one of them changes.
export function applyPrefs() {
  document.documentElement.style.fontSize = SCALES[textStep()];
  document.documentElement.classList.toggle("left-handed", leftHanded());
}
export function setTextStep(step) {
  writeSetting(TEXT, step);
  applyPrefs();
}

// On: nothing is fetched before it is opened (media.js).
export const dataSaver = () => readSetting(SAVER, false) === true;
export const setDataSaver = (on) => writeSetting(SAVER, on);

// Whether a clip starts by itself. One the owner starts always plays.
export const autoplays = () => readSetting(AUTOPLAY, true) !== false;
export const setAutoplay = (on) => writeSetting(AUTOPLAY, on);

// PHONE-UX-19C: how long the last decision can be undone, in seconds (outbox.js holds it that long).
export const UNDO_STEPS = [5, 8, 15, 30];
export const undoSeconds = () => {
  const kept = readSetting(UNDO, 8);
  return UNDO_STEPS.includes(kept) ? kept : 8;
};
export const setUndoSeconds = (seconds) => writeSetting(UNDO, seconds);

// PHONE-UX-19D: the decision buttons and Undo change sides (kit.css, triage.css); swipes stay as they are.
export const leftHanded = () => readSetting(LEFT, false) === true;
export function setLeftHanded(on) {
  writeSetting(LEFT, on);
  applyPrefs();
}

export const vibrates = () => readSetting(VIBRATE, true) !== false;
export const setVibrates = (on) => writeSetting(VIBRATE, on);

// PHONE-UX-31: variations of one prompt open together to pick the ones to keep (features/keepers). Off until chosen.
export const picksKeepers = () => readSetting("rg.pref.keepers", false) === true;
export const setPicksKeepers = (on) => writeSetting("rg.pref.keepers", on);
