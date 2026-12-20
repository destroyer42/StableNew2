// PHONE-UX-19B: what the owner sets for this phone under Settings. Kept on this phone; nothing is sent to the PC.

import { readSetting, writeSetting } from "./settings.js";

const TEXT = "rg.pref.text";
const SAVER = "rg.pref.saver";
const AUTOPLAY = "rg.pref.autoplay";

// The root's size: every type size and space is in rem. Tap targets are in px (core.css), so they stay as they are and
// the picture keeps its room.
const SCALES = { normal: "100%", large: "112.5%", largest: "125%" };
export const TEXT_STEPS = Object.keys(SCALES);

export const textStep = () => {
  const kept = readSetting(TEXT, "normal");
  return TEXT_STEPS.includes(kept) ? kept : "normal";
};
export const applyTextSize = () => (document.documentElement.style.fontSize = SCALES[textStep()]);
export function setTextStep(step) {
  writeSetting(TEXT, step);
  applyTextSize();
}

// On: nothing is fetched before it is opened (media.js).
export const dataSaver = () => readSetting(SAVER, false) === true;
export const setDataSaver = (on) => writeSetting(SAVER, on);

// Whether a clip starts by itself. One the owner starts always plays.
export const autoplays = () => readSetting(AUTOPLAY, true) !== false;
export const setAutoplay = (on) => writeSetting(AUTOPLAY, on);
