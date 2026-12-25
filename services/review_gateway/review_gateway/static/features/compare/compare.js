// Two pictures side by side, flipped or under a slider: a rework or reprocess result against its original, and (in
// stage.js) a job's stage versions of one picture.

import { bus } from "../../core/bus.js";
import { el, sheet, show, toast } from "../../core/dom.js";
import { buzz } from "../../core/haptic.js";
import { t } from "../../core/labels.js";
import { layoutChoices } from "../../core/itemscreen.js";
import { finalOf, isStageGroup } from "../../core/groups.js";
import { holdLists, keepMembers, laneSheet, waitsText } from "../../core/lanefree.js";
import { PREFETCH, clipPreload, clipUrl, mediaUrl, prefetch, soundButtonFor } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { slots } from "../../core/slots.js";
import { currentTriage, isLast, reviewTotal } from "../../core/store.js";
import { runName } from "../../core/text.js";

// --- the pictures and their three views (PHONE-FAST) -----------------------------------------------------------------
// Side by side (tap one to see it alone), flip (tap) and a before/after slider; the phone remembers its choice.
const COMPARE_KEY = "rg.compare";
const COMPARE_MODES = [
  ["side", "Side by side"],
  ["flip", "Flip"],
  ["slider", "Slider"],
];
const SLIDER_REACH = 12; // percent of the width either side of the divider where a drag moves it

// `sides` is [[caption, item], [caption, item]]. A swipe only flips between the two pictures (PHONE-UX-09B: with two
// items on screen a swipe decides nothing, as itemscreen.js says) and a drag slides the slider. `allow` is called once
// both have loaded, or when the owner decides without seeing one. Returns the stage, the view toggles and `setLeft`.
export function comparePictures({ sides, doubleTaps, openViewer, rerender, allow }) {
  const images = sides.map(([name, side]) => sideMedia(name, side));
  const captions = sides.map(([name]) => el("figcaption", { text: name }));
  const sounds = sides.map(([, side], position) => soundButtonFor(side, images[position]));
  const figures = sides.map((_side, position) => el("figure", {}, [captions[position], images[position], sounds[position]]));
  const divider = el("div", { class: "divider", "aria-hidden": "true" });
  const stage = el("div", { class: "stage compare", hook: "compare.stage" }, [...figures, divider]);
  let mode = "side";
  let shown = 1;
  let split = 50; // the slider: the left picture left of it, the right one right of it
  const toggles = COMPARE_MODES.map(([value, text]) =>
    el("button", {
      type: "button",
      text,
      onclick: () => {
        writeSetting(COMPARE_KEY, value);
        setMode(value);
      },
    }),
  );
  const showSide = (position) => {
    shown = position;
    figures.forEach((figure, i) => figure.classList.toggle("shown", i === shown));
  };
  const slide = (percent) => {
    split = Math.min(100, Math.max(0, percent));
    figures[1].style.clipPath = mode === "slider" ? `inset(0 0 0 ${split}%)` : "";
    divider.style.left = `${split}%`;
  };
  const setMode = (value) => {
    mode = value;
    stage.className = `stage compare ${mode}`;
    toggles.forEach((toggle, i) => toggle.setAttribute("aria-pressed", String(COMPARE_MODES[i][0] === mode)));
    divider.hidden = mode !== "slider";
    showSide(shown);
    slide(split);
  };
  const saved = readSetting(COMPARE_KEY, "side");
  setMode(COMPARE_MODES.some(([value]) => value === saved) ? saved : "side");
  const across = (event) => {
    const box = stage.getBoundingClientRect();
    return ((event.clientX - box.left) / (box.width || 1)) * 100;
  };
  const taps = doubleTaps();
  let start = null;
  stage.addEventListener("pointerdown", (event) => {
    const chip = event.target.closest(".chiprow"); // the chips are tapped, never swiped or slid
    start = event.isPrimary && !chip ? { x: event.clientX, y: event.clientY, target: event.target, sliding: mode === "slider" } : null;
  });
  stage.addEventListener("pointermove", (event) => {
    if (start?.sliding && Math.abs(event.clientX - start.x) >= 8) slide(across(event));
  });
  stage.addEventListener("pointercancel", () => (start = null));
  stage.addEventListener("pointerup", (event) => {
    if (!start || event.target.closest(".info")) return (start = null);
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    const touched = figures.findIndex((figure) => figure.contains(start.target));
    start = null;
    if (window.visualViewport && window.visualViewport.scale > 1.05) return;
    const tap = Math.abs(dx) < 8 && Math.abs(dy) < 8;
    const swipe = Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy);
    if (swipe && mode !== "slider") {
      if (mode === "side") {
        shown = dx < 0 ? 1 : 0; // a swipe from the right brings the right-hand picture, as a page turns
        return setMode("flip"); // the saved view stays side by side
      }
      return showSide(1 - shown);
    }
    if (!tap) return;
    const at = across(event);
    // The picture under the finger.
    const side = mode === "slider" ? Number(at >= split) : mode === "flip" ? shown : touched;
    if (side < 0) return;
    const single = () => {
      if (mode === "slider") slide(at);
      else if (mode === "flip") showSide(1 - shown);
      else {
        shown = side;
        setMode("flip"); // one alone for a closer look; the saved view stays side by side
      }
    };
    taps(event.clientX, event.clientY, single, () => openViewer(sides[side][1]));
  });
  let loaded = 0;
  const failed = () =>
    stage.append(
      el("div", { class: "info" }, [
        el("p", { text: "One of the two could not be loaded." }),
        el("button", { type: "button", class: "primary", text: "Try again", onclick: rerender }),
        el("button", { type: "button", text: "Decide without seeing it", onclick: allow }),
      ]),
    );
  for (const image of images) {
    image.addEventListener(image.localName === "video" ? "loadedmetadata" : "load", () => (loaded += 1) === images.length && allow(), { once: true });
    image.addEventListener("error", failed, { once: true });
  }
  // The member strip (LANES-I) puts another version on the left.
  const setLeft = (name, item) => {
    sides[0] = [name, item];
    captions[0].textContent = name;
    const next = sideMedia(name, item);
    images[0].replaceWith(next);
    images[0] = next;
    sounds[0]?.remove();
    sounds[0] = soundButtonFor(item, next);
    if (sounds[0]) figures[0].append(sounds[0]);
  };
  return { stage, toggles, setLeft };
}

const preview = (item) => (item.variants.includes("preview") ? "preview" : "original");

// PHONE-AGAIN-TAKES-2: a remade take is a clip, so each side is a player (muted, looping, still at the poster until
// played) and not a picture.
function sideMedia(name, item) {
  if (item.kind !== "video") return el("img", { src: mediaUrl(item, preview(item)), alt: name, draggable: "false" });
  const video = el("video", {
    src: clipUrl(item),
    poster: mediaUrl(item, "thumb"),
    controls: "",
    loop: "",
    playsinline: "",
    preload: clipPreload(),
    "aria-label": name,
    hook: "compare.clip",
  });
  video.muted = true;
  return video;
}

// The screen around the pictures is the shared item screen (core/itemscreen.js, through the triage's ``screen``): the
// strip (position, ‹ ›, Info, More), the pictures, the tray (this item's state, Lane, ⋯, the view toggles and what
// the caller adds), the buttons (Neither on the left, keeps on the right: ``choices``) and the chips of the last
// decision. Owner, 2026-11-29: the pictures get at least 75% of the height, so the per-item actions (Fix face, Tweak
// prompt, …) open in a sheet from ⋯.
export function showCompare({ item, screen, showStatus, stage, toggles, strip = [], extra = [], choices, last, info, kind }) {
  const { list, index, runId } = currentTriage();
  const tools = () => slots.render("item.tools", { item }).filter(Boolean);
  const more = tools().length
    ? el("button", {
        type: "button",
        class: "compare-tools",
        text: "⋯",
        "aria-label": t("triage.compare.actions"),
        hook: "compare.tools",
        onclick: () => sheet(el("h2", { text: t("triage.compare.actions_title") }), ...tools()),
      })
    : null;
  // LANE-FREE: the lane of the result (or the final), from the tray so the pictures lose no room.
  const target = finalOf(item);
  const title = t(isStageGroup(item) ? "triage.compare.lane_final" : "triage.compare.lane_result");
  const chosen = (lane) => {
    showStatus();
    bus.emit("item:tools", { item: target, place: lane.id });
  };
  const lane = holdLists()
    ? el("button", { type: "button", text: `${t("triage.lane")} ▾`, "aria-label": title, hook: "compare.lane", onclick: () => laneSheet(target, title, chosen) })
    : null;
  const state = el("span", { id: "state", role: "status", hook: "triage.state" });
  const views = el("div", { class: "modes", role: "group", "aria-label": t("triage.compare.view"), hook: "compare.views" }, [...toggles, ...strip]);
  const tray = [state, lane, more, views, ...extra].filter(Boolean);
  show(runName(runId), true, screen({ kind: `multi ${kind}`, info, stage, tray, trayKind: "cmp-tray", choices, last }));
  showStatus();
  prefetch(list.slice(index + 1, index + 1 + PREFETCH));
}

// The choices stay off until the pictures are there, as the triage's do.
export function holdChoices(item, choices) {
  const current = currentTriage();
  current.ready = false;
  for (const choice of choices) choice.disabled = true;
  return () => {
    if (currentTriage() !== current || current.list[current.index] !== item) return;
    current.ready = true;
    for (const choice of choices) choice.disabled = false;
  };
}

// --- a rework or reprocess result against its original (PHONE-FAST d, k) ------------------------------------------

export function renderCompare({ item, screen, advance, rerender, showStatus, doubleTaps, openViewer, chips }) {
  const original = item.compare;
  const word = t(original.desk ? "triage.compare.reprocess" : item.kind === "video" ? "triage.compare.take" : "triage.compare.rework");
  const sides = [
    [t("triage.compare.original"), original],
    [word, item],
  ];
  const choice = (className, text, label, onclick, hook) => el("button", { type: "button", class: className, text, "aria-label": label, onclick, hook });
  const decide = (kept, dropped) => pick(advance, item, kept, dropped);
  // Neither | Original, Both | Rework. LANES-I: a pair has Neither (design table, PHONE-FAST d, h, k).
  const neither = choice("delete", t("triage.compare.neither"), t("triage.compare.neither"), () => decide([], [item, original]), "compare.neither");
  const keepOriginal = choice("keep", t("triage.compare.original"), t("triage.compare.keep_original"), () => decide([original], [item]), "compare.original");
  const both = choice("keep", t("triage.compare.both"), t("triage.compare.keep_both"), () => decide([item, original], []), "compare.both");
  const keepResult = choice("keep", word, t("triage.compare.keep_result", { what: word.toLowerCase() }), () => decide([item], [original]), "compare.result");
  const allow = holdChoices(item, [neither, keepOriginal, both, keepResult]);
  const { stage, toggles } = comparePictures({ sides, doubleTaps, openViewer, rerender, allow });
  const [info] = slots.render("item.info", { item, other: original });
  stage.append(info);
  const extra = [
    // PHONE-REWORK-KNOBS: what was changed for this rework.
    item.info && item.info.phone_settings
      ? el("p", { class: "muted compare-changes", text: t("triage.compare.changes", { word, what: item.info.phone_settings }) })
      : null,
    ...slots.render("item.result", { item }),
  ].filter(Boolean);
  const choices = layoutChoices(neither, [keepOriginal, both], keepResult);
  showCompare({ item, screen, showStatus, stage, toggles, extra, choices, last: [chips()], info, kind: "pair-compare" });
}

// Each kept side stays in the lane it is in (LANE-FREE), with the reasons and note it was kept with.
function pick(advance, result, kept, dropped, confirmed = false) {
  const triage = currentTriage();
  if (!triage || Date.now() < triage.lockedUntil) return;
  if (!triage.ready) {
    toast("Still loading");
    return;
  }
  const warning = dropped.length && !confirmed && slots.claim("delete.warn", { items: dropped });
  if (warning) return warning.confirm(() => pick(advance, result, kept, dropped, true));
  const hold = holdLists();
  // An original that waits in a lane for its result (Rework holds the upload) is done with this pick: it leaves the lane.
  const stays = (side) => {
    const members = keepMembers(hold, side);
    return side !== result && waitsText(hold, members.lane) ? {} : members;
  };
  decideUndoably(
    [...kept.map((side) => [side, "keep"]), ...dropped.map((side) => [side, "delete"])].map(([side, verdict]) => {
      const before = side.decision;
      const tags = before ? before.tags : [];
      return [
        side,
        verdict,
        verdict === "keep" && Boolean(before && before.favorite),
        verdict === "keep" ? tags : tags.filter((tag) => tag !== "needs_fix"),
        hold && verdict === "keep" ? stays(side) : {},
      ];
    }),
  );
  buzz();
  toast(!dropped.length ? "Both kept" : !kept.length ? "Neither kept; both go to the archive" : "Picked; the other goes to the archive");
  advance();
}
