// The frame arithmetic of the harvest screen, and its scrub bar with the chosen part. A mark is the presentation time
// of the frame on screen; the PC turns it into a frame number with the clip's own exact rate.

import { el } from "../../core/dom.js";

export const FPS_UNTIL_KNOWN = 24;
const EPS = 1e-3; // of a frame: a time that is a frame's start belongs to that frame

export const frameAt = (seconds, fps) => Math.max(0, Math.floor(seconds * fps + EPS));

// The start time of the frame on screen: the time the browser says it drew, while that agrees with the player.
export function seenTime(video, fps) {
  const at = video.currentTime || 0;
  const drawn = video.shownAt; // core/media.js keeps it, where the browser tells
  if (Number.isFinite(drawn) && Math.abs(drawn - at) < 1.5 / fps) return drawn;
  return frameAt(at, fps) / fps;
}

// One frame back or on, paused. The seek goes to the middle of the frame, so the browser draws that one.
export function stepFrame(video, by, fps, duration) {
  const last = duration > 0 ? Math.max(0, Math.round(duration * fps) - 1) : Number.MAX_SAFE_INTEGER;
  const next = Math.min(last, Math.max(0, frameAt(seenTime(video, fps), fps) + by));
  video.pause();
  video.shownAt = Number.NaN; // what was drawn before is not what comes next
  video.currentTime = (next + 0.5) / fps;
}

const seconds = (value) => value.toFixed(1);

// What the bar says beside itself.
export function spanText({ first, last }, at) {
  if (first !== null && last !== null) return last < first ? "Set End after Start." : `${seconds(first)}–${seconds(last)} s`;
  if (first !== null) return `${seconds(first)} s –`;
  if (last !== null) return `– ${seconds(last)} s`;
  return `${seconds(at)} s`;
}

export function scrubBar(onSeek) {
  const range = el("input", { type: "range", min: "0", max: "1", step: "any", value: "0", "aria-label": "Position" });
  const part = el("span", { class: "harvest-part", "aria-hidden": "true", hidden: "" });
  const text = el("span", { class: "harvest-span", role: "status" });
  range.addEventListener("input", () => onSeek(Number(range.value)));
  return {
    node: el("div", { class: "harvest-scrub" }, [el("div", { class: "harvest-track" }, [part, range]), text]),
    draw({ marks, at, duration, fps }) {
      const length = duration > 0 ? duration : 1;
      range.max = String(length);
      range.value = String(Math.min(at, length));
      const { first, last } = marks;
      part.hidden = first === null || last === null || last < first;
      if (!part.hidden) {
        part.style.left = `${Math.min(100, (first / length) * 100)}%`;
        part.style.width = `${Math.min(100, ((last + 1 / fps - first) / length) * 100)}%`;
      }
      const said = spanText(marks, at);
      if (text.textContent !== said) text.textContent = said;
    },
  };
}
