// Media addresses, the element that shows one item, and the renditions fetched ahead.

import { el } from "./dom.js";
import { fetchAhead } from "./media-cache.js";
import { autoplays, dataSaver } from "./prefs.js";

export const PREFETCH = 4;

export const mediaPath = (item) =>
  `/media/${encodeURIComponent(item.library_id)}/${encodeURIComponent(item.sha256)}`;

export const mediaUrl = (item, variant) => `${mediaPath(item)}/${variant}`;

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

export function mediaElement(item) {
  const poster = mediaUrl(item, "thumb");
  if (item.kind === "video") {
    const variant = item.variants.includes("video") ? "video" : "original";
    const video = el("video", { src: mediaUrl(item, variant), poster, controls: "", loop: "", playsinline: "", preload: clipPreload() });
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
