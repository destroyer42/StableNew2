// Media addresses, the element that shows one item, and the renditions fetched ahead.

import { el } from "./dom.js";
import { clipAddress, fetchAhead } from "./media-cache.js";
import { autoplays, dataSaver } from "./prefs.js";

export const PREFETCH = 4;

export const mediaPath = (item) =>
  `/media/${encodeURIComponent(item.library_id)}/${encodeURIComponent(item.sha256)}`;

export const mediaUrl = (item, variant) => `${mediaPath(item)}/${variant}`;

// A clip's player: the phone-sized version, the downloaded copy of it when there is one (PHONE-UX-24), or the original.
export const clipUrl = (item) => clipAddress(mediaUrl(item, item.variants.includes("video") ? "video" : "original"));

// CONT-EDIT: the presentation time of the frame last drawn, where the browser says; else the player's position.
export const shownTime = (video) => (Number.isFinite(video.shownAt) ? video.shownAt : video.currentTime);

function watchFrames(video) {
  if (!video.requestVideoFrameCallback) return;
  const seen = (_, frame) => {
    video.shownAt = frame.mediaTime;
    video.requestVideoFrameCallback(seen);
  };
  video.requestVideoFrameCallback(seen);
}

// PHONE-UX-26: under data saver nothing starts by itself, whatever the autoplay setting says, and a player reads only
// what it needs to show its still picture and length.
export const startsItself = () => autoplays() && !dataSaver();
export const clipPreload = () => (dataSaver() ? "metadata" : "auto");

// AUDIO-DO-NOW: one player sounds at a time, whether it was turned on by the button or the player's own controls.
document.addEventListener?.(
  "volumechange",
  (event) => {
    const loud = event.target;
    if (!(loud instanceof HTMLVideoElement) || loud.muted) return;
    for (const other of document.querySelectorAll("video")) if (other !== loud) other.muted = true;
  },
  true,
);

// Players start muted; one tap turns a clip's sound on. The press stays off the swipe surface under it.
export function soundButton(video) {
  const button = el("button", {
    type: "button",
    class: "sound-toggle",
    hook: "core.sound",
    onclick: (event) => {
      event.stopPropagation();
      video.muted = !video.muted;
      if (!video.muted) video.play?.().catch(() => {});
    },
  });
  button.addEventListener("pointerdown", (event) => event.stopPropagation());
  const paint = () => {
    button.textContent = video.muted ? "🔇 Sound off" : "🔊 Sound on";
    button.setAttribute("aria-pressed", String(!video.muted));
  };
  video.addEventListener("volumechange", paint);
  paint();
  return button;
}

// Only a clip recorded with sound gets the button (item.info.has_sound); it is also the phone's mark for such a clip.
export const soundButtonFor = (item, video) => (item?.info?.has_sound ? soundButton(video) : null);

export function mediaElement(item) {
  const poster = mediaUrl(item, "thumb");
  if (item.kind === "video") {
    const video = el("video", { src: clipUrl(item), poster, controls: "", loop: "", playsinline: "", preload: clipPreload() });
    video.muted = true;
    video.autoplay = startsItself();
    watchFrames(video);
    return video;
  }
  const variant = item.variants.includes("preview") ? "preview" : "original";
  return el("img", { src: mediaUrl(item, variant), alt: "", draggable: "false" });
}

// The next few phone renditions: the service worker saves them. Without one, they are held so the browser does not
// drop the requests. Originals are never fetched ahead.
let ahead = [];
export function prefetch(items) {
  if (dataSaver()) return;
  const urls = items.map((item) =>
    mediaUrl(item, item.kind === "image" && item.variants.includes("preview") ? "preview" : "thumb"),
  );
  ahead = fetchAhead(urls) ? [] : urls.map((url) => Object.assign(new Image(), { src: url }));
}
