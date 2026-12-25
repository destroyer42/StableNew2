// Zoom and full resolution: the double tap, pinch zoom and pan, the decide screen's zoom in place and the full-size
// viewer.

import { el } from "./dom.js";
import { t } from "./labels.js";
import { mediaUrl, soundButtonFor } from "./media.js";

// --- zoom and full resolution (PHONE-FAST, PHONE-UX-11) -----------------------------------------------------------
// The rendition stays the default; the original is loaded only when the owner zooms or asks for it. On the decide
// screen a double tap or a pinch zooms the picture where it is, a drag pans it and a double tap goes back to fit. The
// full-size viewer ("See it full size", and a double tap on a compare) has the same gestures over the whole screen, and
// a double tap at fit closes it.

const DOUBLE_TAP_MS = 300;
const TAP_REACH = 40; // px between the two taps
const DOUBLE_ZOOM = 2.5; // what a double tap on the stage zooms to
const ZOOMED = 1.01; // past this the picture is zoomed: a drag pans it and decides nothing

// Tell one tap from two on the same spot; the single tap waits to see whether a second one comes.
export function doubleTaps() {
  let last = null;
  return (x, y, single, double) => {
    if (last && Math.hypot(x - last.x, y - last.y) < TAP_REACH) {
      clearTimeout(last.timer);
      last = null;
      double();
      return;
    }
    const timer = setTimeout(() => {
      last = null;
      single();
    }, DOUBLE_TAP_MS);
    last = { x, y, timer };
  };
}

export function closeViewer() {
  document.querySelector(".viewer")?.remove();
}

// ``caption`` says what the picture is and ``failed`` what to say when it cannot be read. A clip plays its own full file.
export function openViewer(item, { caption = "", failed = "" } = {}) {
  closeViewer();
  const clip = item.kind === "video";
  const image = clip
    ? el("video", { src: mediaUrl(item, "original"), controls: "", playsinline: "", preload: "metadata", hook: "triage.viewer-video" })
    : el("img", { src: mediaUrl(item, "original"), alt: t("triage.full_resolution"), draggable: "false", hook: "triage.viewer-image" });
  const sound = clip ? soundButtonFor(item, image) : null;
  if (sound) image.muted = true; // as every player: one tap turns the sound on
  const status = el("p", { class: "viewer-status", role: "status", text: t("triage.loading_full"), hook: "triage.viewer-status" });
  const close = el("button", { type: "button", class: "viewer-close", text: t("core.close"), onclick: closeViewer, hook: "triage.viewer-close" });
  const about = caption ? el("p", { class: "viewer-caption", text: caption, hook: "triage.viewer-caption" }) : null;
  const node = el("div", { class: "viewer", role: "dialog", "aria-modal": "true", hook: "triage.viewer" }, [image, status, about, close, sound]);
  image.addEventListener(clip ? "loadedmetadata" : "load", () => (status.hidden = true), { once: true });
  image.addEventListener("error", () => (status.textContent = failed || t("triage.full_failed")), {
    once: true,
  });
  if (clip) return document.body.append(node); // the player's own controls; nothing to zoom
  const zoom = attachZoom(node, image, {
    starts: (event) => !event.target.closest(".viewer-close"),
    doubled: () => (zoom.zoomed() ? zoom.fit() : closeViewer()),
  });
  document.body.append(node);
}

// The decide screen's picture, zoomed where it is. The original replaces the rendition once it has loaded; if it cannot
// be loaded the rendition stays, and a line says so while zoomed. Returns the zoom: a zoomed picture takes no swipe.
export function zoomInPlace(stage, image, item) {
  const status = el("p", { class: "viewer-status", role: "status", hidden: "", hook: "triage.zoom-status" });
  let was = false;
  let asked = !item.variants.includes("preview"); // without a rendition the picture on screen is the original
  const loadOriginal = () => {
    asked = true;
    status.textContent = t("triage.loading_full");
    const original = el("img", { src: mediaUrl(item, "original"), alt: "" });
    original.addEventListener("load", () => {
      image.src = original.getAttribute("src");
      status.remove();
    });
    original.addEventListener("error", () => {
      asked = false; // the next zoom asks again
      status.textContent = t("triage.full_failed");
    });
    stage.append(status);
  };
  stage.classList.add("zoomable");
  const zoom = attachZoom(stage, image, {
    starts: (event) => event.target === image && image.naturalWidth > 0,
    doubled: (point) => (zoom.zoomed() ? zoom.fit() : zoom.to(DOUBLE_ZOOM, point)),
    changed: () => {
      const is = zoom.zoomed();
      stage.toggleAttribute("data-zoomed", is);
      status.hidden = !is;
      if (is && !was && !asked) loadOriginal();
      was = is;
    },
  });
  return zoom;
}

// Pinch, drag and double tap on ``image`` inside ``frame``. ``starts`` says which touches count, ``doubled`` answers a
// double tap (with where it was, from the frame's middle) and ``changed`` hears every new view.
function attachZoom(frame, image, { starts, doubled, changed = () => {} }) {
  const view = { scale: 1, x: 0, y: 0 }; // the picture's zoom and its offset from the middle
  const fingers = new Map();
  const taps = doubleTaps();
  let from = null; // the view and fingers a gesture started from
  let moved = false;
  const zoomed = () => view.scale > ZOOMED;
  const clamp = (value, limit) => Math.min(limit, Math.max(-limit, value));
  const apply = () => {
    const box = frame.getBoundingClientRect();
    // The picture inside its element (object-fit: contain): a pan stops at its edges, not at the bars beside it.
    const fitted = image.naturalWidth ? Math.min(image.offsetWidth / image.naturalWidth, image.offsetHeight / image.naturalHeight) : 0;
    const width = fitted ? image.naturalWidth * fitted : image.offsetWidth;
    const height = fitted ? image.naturalHeight * fitted : image.offsetHeight;
    const most = Math.max(4, (2 * (image.naturalWidth || 0)) / (width || 1));
    view.scale = Math.min(most, Math.max(1, view.scale));
    view.x = clamp(view.x, Math.max(0, (width * view.scale - box.width) / 2));
    view.y = clamp(view.y, Math.max(0, (height * view.scale - box.height) / 2));
    image.style.transform = view.scale === 1 ? "" : `translate(${view.x}px, ${view.y}px) scale(${view.scale})`;
    changed();
  };
  const offset = (x, y) => {
    const box = frame.getBoundingClientRect();
    return { x: x - box.left - box.width / 2, y: y - box.top - box.height / 2 };
  };
  const gesture = () => {
    const [a, b = a] = [...fingers.values()];
    return { ...offset((a.x + b.x) / 2, (a.y + b.y) / 2), spread: Math.hypot(a.x - b.x, a.y - b.y) };
  };
  const begin = () => (from = fingers.size ? { scale: view.scale, left: view.x, top: view.y, at: gesture() } : null);
  // The spot that was under ``at`` in the view ``before`` stays under ``now``.
  const move = (before, at, now, scale) => {
    view.scale = scale;
    view.x = now.x - ((at.x - before.left) / before.scale) * scale;
    view.y = now.y - ((at.y - before.top) / before.scale) * scale;
    apply();
  };
  const fit = () => {
    Object.assign(view, { scale: 1, x: 0, y: 0 });
    apply();
  };
  const to = (scale, point) => move({ scale: view.scale, left: view.x, top: view.y }, point, point, scale);
  frame.addEventListener("pointerdown", (event) => {
    if (!starts(event)) return;
    if (!fingers.size) moved = false;
    fingers.set(event.pointerId, { x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY });
    if (fingers.size > 1) moved = true;
    frame.setPointerCapture?.(event.pointerId);
    begin();
  });
  frame.addEventListener("pointermove", (event) => {
    const finger = fingers.get(event.pointerId);
    if (!finger || !from) return;
    finger.x = event.clientX;
    finger.y = event.clientY;
    if (Math.hypot(finger.x - finger.startX, finger.y - finger.startY) >= 8) moved = true;
    if (fingers.size === 1 && !zoomed()) return; // one finger at fit is the swipe's
    const factor = fingers.size > 1 && from.at.spread ? gesture().spread / from.at.spread : 1;
    move(from, from.at, gesture(), from.scale * factor);
  });
  const lift = (event) => {
    if (!fingers.delete(event.pointerId)) return;
    begin();
    if (!fingers.size && !zoomed() && view.scale !== 1) fit(); // a pinch that ended just short of fit
    if (fingers.size || moved || event.type === "pointercancel") return;
    taps(
      event.clientX,
      event.clientY,
      () => {},
      () => doubled(offset(event.clientX, event.clientY)),
    );
  };
  frame.addEventListener("pointerup", lift);
  frame.addEventListener("pointercancel", lift);
  return { zoomed, fit, to };
}
