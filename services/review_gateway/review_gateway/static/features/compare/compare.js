// Two pictures side by side, flipped or under a slider: a rework or reprocess result against its original, and (in
// stage.js) a job's stage versions of one picture.

import { bus } from "../../core/bus.js";
import { el, sheet, show, toast } from "../../core/dom.js";
import { finalOf, isStageGroup, memberHeld } from "../../core/groups.js";
import { holdLists, keepMembers, laneSheet } from "../../core/lanefree.js";
import { PREFETCH, mediaUrl, prefetch } from "../../core/media.js";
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

// The swipe a group decides with (LANES-I): as the triage's, right keeps, left deletes, up is the favourite.
function swipeChoice(dx, dy) {
  if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.3) return dx > 0 ? "keep" : "delete";
  if (dy < -90 && Math.abs(dy) > Math.abs(dx) * 1.3) return "favorite";
  return null;
}

// `sides` is [[caption, item], [caption, item]]. Without `onSwipe` a swipe flips (flip view) and a drag slides (slider);
// with it a swipe decides, a drag that starts on the divider slides and a tap flips. `allow` is called once both have
// loaded, or when the owner decides without seeing one. Returns the stage, the view toggles and `setLeft`.
export function comparePictures({ sides, chips, doubleTaps, openViewer, rerender, allow, onSwipe = null }) {
  const images = sides.map(([name, side]) => el("img", { src: mediaUrl(side, preview(side)), alt: name, draggable: "false" }));
  const captions = sides.map(([name]) => el("figcaption", { text: name }));
  const figures = sides.map((_side, position) => el("figure", {}, [captions[position], images[position]]));
  const divider = el("div", { class: "divider", "aria-hidden": "true" });
  const hint = el("div", { class: "hint", hidden: "" });
  // REVIEW-LANES: it holds the chip row of the decision before it, as the triage's own item does.
  const stage = el("div", { class: "stage compare" }, [...figures, divider, onSwipe ? hint : null, chips ? chips() : null]);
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
  const reset = () => {
    start = null;
    hint.hidden = true;
  };
  stage.addEventListener("pointerdown", (event) => {
    const chip = event.target.closest(".chiprow"); // the chips are tapped, never swiped or slid
    const sliding = mode === "slider" && (!onSwipe || Math.abs(across(event) - split) <= SLIDER_REACH);
    start = event.isPrimary && !chip ? { x: event.clientX, y: event.clientY, target: event.target, sliding } : null;
  });
  stage.addEventListener("pointermove", (event) => {
    if (!start) return;
    if (start.sliding && Math.abs(event.clientX - start.x) >= 8) return slide(across(event));
    if (!onSwipe) return;
    const choice = swipeChoice(event.clientX - start.x, event.clientY - start.y);
    hint.hidden = !choice;
    if (choice) {
      hint.className = `hint ${choice}`;
      hint.textContent = { keep: "KEEP FINAL", delete: "NEITHER", favorite: "★ FINAL" }[choice];
    }
  });
  stage.addEventListener("pointercancel", reset);
  stage.addEventListener("pointerup", (event) => {
    if (!start || event.target.closest(".info")) return reset();
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    const touched = figures.findIndex((figure) => figure.contains(start.target));
    const { sliding } = start;
    reset();
    const zoomed = window.visualViewport && window.visualViewport.scale > 1.05;
    if (zoomed) return;
    const tap = Math.abs(dx) < 8 && Math.abs(dy) < 8;
    const swipe = Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy);
    if (onSwipe && !sliding && !tap) {
      const choice = swipeChoice(dx, dy);
      return choice && onSwipe(choice);
    }
    if (mode === "flip" && swipe) return showSide(1 - shown);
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
    image.addEventListener("load", () => (loaded += 1) === images.length && allow(), { once: true });
    image.addEventListener("error", failed, { once: true });
  }
  // The member strip (LANES-I) puts another version on the left.
  const setLeft = (name, item) => {
    sides[0] = [name, item];
    captions[0].textContent = name;
    images[0].alt = name;
    images[0].src = mediaUrl(item, preview(item));
  };
  return { stage, toggles, setLeft };
}

const preview = (item) => (item.variants.includes("preview") ? "preview" : "original");

// The screen around the pictures: a thin status line, the view toggles (and what shares their line), the stage, what
// goes under it and the action row between ‹ and › at the bottom. Owner, 2026-11-29: the pictures get at least 75% of
// the height under the header, so the per-item actions (Fix face, Tweak prompt, …) open in a sheet from ⋯.
export function showCompare({ item, step, showStatus, stage, toggles, strip = [], below = [], choices, info, actionsClass }) {
  const { list, index, runId } = currentTriage();
  const tools = () => slots.render("item.tools", { item }).filter(Boolean);
  const more = tools().length
    ? el("button", {
        type: "button",
        class: "compare-tools",
        text: "⋯",
        "aria-label": "Actions for this picture",
        onclick: () => sheet(el("h2", { text: "Actions" }), ...tools()),
      })
    : null;
  const button = (text, label, onclick) => el("button", { type: "button", text, "aria-label": label, onclick });
  // LANE-FREE: the lane of the result (or the final), from the status line so the pictures lose no room.
  const target = finalOf(item);
  const title = isStageGroup(item) ? "Lane for the final" : "Lane for the result";
  const chosen = (lane) => {
    showStatus();
    bus.emit("item:tools", { item: target, place: lane.id });
  };
  const lane = holdLists() ? button("Lane ▾", title, () => laneSheet(target, title, chosen)) : null;
  const previous = button("‹", "Previous item", () => step(-1));
  previous.disabled = index === 0;
  const next = button("›", "Next item", () => step(1));
  next.disabled = isLast(index);
  show(
    runName(runId),
    true,
    el("div", { class: "triage" }, [
      el("div", { class: "status compare-status" }, [
        el("span", { id: "state", role: "status" }),
        lane,
        more,
        el("button", { type: "button", text: `${index + 1} / ${reviewTotal()} · More info`, onclick: () => (info.hidden = !info.hidden) }),
      ]),
      el("div", { class: "modes", role: "group", "aria-label": "Compare view" }, [...toggles, ...strip]),
      stage,
      ...below,
      el("div", { class: `actions ${actionsClass}` }, [previous, ...choices, next]),
    ]),
  );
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

export function renderCompare({ item, step, advance, rerender, showStatus, doubleTaps, openViewer, chips }) {
  const original = item.compare;
  const result = original.desk ? "Reprocess" : "Rework";
  const sides = [
    ["Original", original],
    [result, item],
  ];
  const choice = (text, label, onclick) => el("button", { type: "button", class: "keep", text, "aria-label": label, onclick });
  const decide = (kept, dropped) => pick(advance, item, kept, dropped);
  const choices = [
    choice("Keep original", "Keep original", () => decide([original], [item])),
    choice(`Keep ${result.toLowerCase()}`, `Keep ${result.toLowerCase()}`, () => decide([item], [original])),
    choice("Keep both", "Keep both", () => decide([item, original], [])),
    // LANES-I: a pair gains Neither (design table, PHONE-FAST d, h, k).
    Object.assign(choice("Neither", "Neither", () => decide([], [item, original])), { className: "delete" }),
  ];
  const allow = holdChoices(item, choices);
  const { stage, toggles } = comparePictures({ sides, chips, doubleTaps, openViewer, rerender, allow });
  const [info] = slots.render("item.info", { item, other: original });
  stage.append(info);
  const below = [
    // PHONE-REWORK-KNOBS: what was changed for this rework.
    item.info && item.info.phone_settings
      ? el("p", { class: "muted compare-changes", text: `${result} with ${item.info.phone_settings}` })
      : null,
    ...slots.render("item.result", { item }),
  ];
  showCompare({ item, step, showStatus, stage, toggles, below, choices, info, actionsClass: "compare-actions" });
}

// ``result`` held in a lane (LANE-FREE) stays in it when kept.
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
  const stays = hold && memberHeld(result) ? keepMembers(hold, result) : {};
  decideUndoably(
    [...kept.map((side) => [side, "keep"]), ...dropped.map((side) => [side, "delete"])].map(([side, verdict]) => {
      const before = side.decision;
      const tags = before ? before.tags : [];
      return [
        side,
        verdict,
        verdict === "keep" && Boolean(before && before.favorite),
        verdict === "keep" ? tags : tags.filter((tag) => tag !== "needs_fix"),
        side === result && verdict === "keep" ? stays : {},
      ];
    }),
  );
  if (navigator.vibrate) navigator.vibrate(15);
  toast(!dropped.length ? "Both kept" : !kept.length ? "Neither kept; both go to the archive" : "Picked; the other goes to the archive");
  advance();
}
