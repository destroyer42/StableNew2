// The clip screen's gestures: the swipes are the core's (core/itemscreen.js: right Keep, left Delete, up a favourite);
// this says when one is not a swipe here, and adds the tap that pauses or plays.

import { swipeStage } from "../../core/itemscreen.js";

// The bottom of a video is its scrub bar; dragging there must never decide anything.
const scrubbing = (video, event) => event.clientY > video.getBoundingClientRect().bottom - 72;

// ``decide(verdict, favorite)`` takes what the swipe chose.
export function attachSwipe(stage, video, decide) {
  swipeStage(stage, {
    media: video,
    items: 1,
    blocked: (event) => scrubbing(video, event) || !!event.target.closest(".info"),
    onDecide: (choice) => decide(choice === "delete" ? "delete" : "keep", choice === "favorite"),
    hook: "triage.swipe-hint",
  });
  let down = null;
  stage.addEventListener("pointerdown", (event) => {
    down = scrubbing(video, event) || event.target.closest(".info") ? null : { x: event.clientX, y: event.clientY };
  });
  stage.addEventListener("pointerup", (event) => {
    const from = down;
    down = null;
    if (!from || Math.abs(event.clientX - from.x) >= 8 || Math.abs(event.clientY - from.y) >= 8) return;
    if (video.paused) video.play().catch(() => {}); // a clip the browser cannot play stays as it is
    else video.pause();
  });
}
