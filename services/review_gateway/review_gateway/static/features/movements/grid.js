// Create > Movements: a two-column grid of the PC's movements, newest first, with a small looping preview each. Only the
// tiles on screen play, and at most four at a time, so a long list costs no more than a short one; a phone that asks for
// reduced motion shows the poster and plays nothing here. A tile opens the movement full screen.

import { refreshSection } from "../../core/catalog.js";
import { el, show } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { startsItself } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { NAME, listed, lengthText, mediaUrl, published, total } from "./model.js";

export const PLAYING = 4;
const VISIBLE = 0.5; // of a tile, to count as on screen

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// Create: a card like Prompt packs' and Clip lab's, once the PC has published its movements and there are some.
export function movementsCard() {
  const count = listed().length;
  return {
    id: "movements",
    order: 71,
    hook: "create.movements",
    title: t("create.movements.title"),
    summary: t("create.movements.summary"),
    reason: !canQueue() ? t("create.needs_queue") : count ? "" : t("create.movements.off"),
    count: count ? total() || count : 0,
    open: () => (location.hash = "#/create/movements"),
  };
}

function play(video) {
  if (!video.getAttribute("src")) video.setAttribute("src", video.dataset.src); // a tile fetches only once it is seen
  video.dataset.loop = "on";
  video.play().catch(() => {});
}

function pause(video) {
  video.dataset.loop = "off";
  video.pause();
}

// Plays the first PLAYING of the tiles that are on screen (in page order) and pauses the rest.
function loopWhenSeen(videos) {
  const seen = new Set();
  const still = !startsItself() || matchMedia("(prefers-reduced-motion: reduce)").matches;
  const balance = () => {
    const showing = videos.filter((video) => seen.has(video));
    for (const video of videos) {
      if (still || !showing.slice(0, PLAYING).includes(video)) pause(video);
      else play(video);
    }
  };
  const observer = new IntersectionObserver(
    (entries) => {
      if (!videos[0]?.isConnected) return observer.disconnect(); // the screen was left
      for (const entry of entries) (entry.isIntersecting ? seen.add(entry.target) : seen.delete(entry.target));
      balance();
    },
    { threshold: VISIBLE },
  );
  for (const video of videos) {
    video.dataset.loop = "off";
    observer.observe(video);
  }
  document.addEventListener("visibilitychange", () => document.hidden && videos.forEach(pause), { once: true });
}

// The tile's picture: the looping preview with its poster, else the poster, else the name.
function frame(movement, videos) {
  const preview = mediaUrl(movement.preview);
  const poster = mediaUrl(movement.poster);
  if (preview) {
    const video = el("video", { class: "movement-picture", loop: "", playsinline: "", preload: "none", "aria-hidden": "true", "data-src": preview });
    if (poster) video.setAttribute("poster", poster);
    video.muted = true;
    videos.push(video);
    return video;
  }
  if (poster) return el("img", { class: "movement-picture", src: poster, alt: "", draggable: "false" });
  return el("span", { class: "movement-none", text: "No preview yet" });
}

function tile(movement, videos) {
  const length = lengthText(movement);
  const open = () => (location.hash = `#/create/movement/${encodeURIComponent(movement.id)}`);
  return el("button", { type: "button", class: "movement-tile", "aria-label": `${movement.name}${length ? `, ${length}` : ""}`, onclick: open }, [
    el("span", { class: "movement-frame" }, [frame(movement, videos)]),
    el("span", { class: "movement-caption" }, [el("span", { class: "movement-name", text: movement.name }), el("span", { class: "muted", text: length })]),
  ]);
}

export async function showMovements(view) {
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return show("Movements", true, el("p", { class: "muted", text: "This phone may not queue work on the PC." }));
  await refreshSection(NAME, 0);
  if (!view.alive()) return;
  const movements = listed();
  if (!movements.length) {
    const said = published() ? "No movements yet. Harvest part of a clip from the Harvest lane and it appears here." : "The PC has not published its movements yet.";
    return show("Movements", true, el("p", { class: "muted", text: said }));
  }
  const videos = [];
  const grid = el("section", { class: "movement-grid", "aria-label": "Movements" }, movements.map((movement) => tile(movement, videos)));
  const more = total() > movements.length ? el("p", { class: "muted", text: `Showing the newest ${plural(movements.length, "movement")} of ${total()}.` }) : null;
  show("Movements", true, grid, more);
  if (videos.length) loopWhenSeen(videos);
}

// A reopened screen is redrawn by the "catalog:changed" the section's refresh raises, never from here.
export async function refreshMovements() {
  if (canQueue()) await refreshSection(NAME, 15000);
  return false;
}
