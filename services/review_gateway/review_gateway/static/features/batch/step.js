// PHONE-BATCH PB-4: Step through. One picture at a time, full screen: a tap on Face, Hands, Both, Edit prompt or Clip MARKS it and
// moves on; nothing is sent while stepping. Marks are kept on this phone (a reload does not lose them). Done lists what was
// marked, and each kind then opens the settings sheet and summary of its own package (Do ▾ > Fix face, Tweak prompt, Make
// clips), one after another, each of which can be left for later. The sheets are the existing ones: this file only
// chooses which pictures go to which, so no wire or PC change. The fixes of one stepping share one batch reference (one
// Review batch in History); Tweak prompt and Make clips keep their own, which name their inbox group.

import { actionLabel } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { PREFETCH, mediaElement, prefetch, soundButtonFor } from "../../core/media.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { slots } from "../../core/slots.js";
import { key } from "../../core/store.js";
import { batchOffer, newId } from "./loop.js";
import { openFixSheet, sort, whyLess } from "./sheet.js";
import { openTweakSheet } from "./tweak.js";

const STORE = "rg.step.marks"; // {"<library_id>/<sha256>": {k: kind, at: ms}}, this phone only
const KEEP_MS = 14 * 24 * 3600 * 1000; // a mark nobody acted on is forgotten after two weeks
const KINDS = [
  { id: "fix_face", mark: "Face", fix: true },
  { id: "fix_hands", mark: "Hands", fix: true },
  { id: "fix_both", mark: "Both", fix: true },
  { id: "tweak", mark: "Edit prompt" },
  { id: "clip", mark: "Clip" },
];
const kindOf = (id) => KINDS.find((kind) => kind.id === id);
const label = (kind) => (kind.fix ? actionLabel(kind.id) : kind.id === "tweak" ? "Edit prompt" : "Make clips");
const short = (kind) => (kind.fix ? actionLabel(kind.id) : kind.mark); // "Fix hands 7 · Tweak 3 · Clip 4"
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const button = (text, onclick, extra = {}) => el("button", { type: "button", text, onclick, ...extra });

let run = null; // {items, index, marks: Map(key -> kind id), kinds, done, plan, node}
let probing = false;

// What this PC offers to do with a batch of pictures: the fixes and Tweak prompt the settings section names, and Make
// clips where the clips feature contributes it (found through the slot, not imported).
function offered(items) {
  const offer = batchOffer();
  const kinds = KINDS.filter((kind) => (kind.fix ? offer?.actions?.includes(kind.id) : kind.id === "tweak" && offer?.actions?.includes("prompt_edit")));
  if (!probing) {
    probing = true; // asking the slot reaches this contribution too
    try {
      if (slots.render("select.actions", { items, total: items.length, place: "step" }).some((entry) => entry.id === "make_clips")) kinds.push(kindOf("clip"));
    } finally {
      probing = false;
    }
  }
  return kinds;
}

// --- marks kept on the phone ---------------------------------------------------------------------------------------

function loadMarks(items, kinds) {
  const all = readSetting(STORE, {});
  const now = Date.now();
  const marks = new Map();
  for (const item of items) {
    const found = all[key(item)];
    if (found && now - found.at < KEEP_MS && kinds.some((kind) => kind.id === found.k)) marks.set(key(item), found.k);
  }
  return marks;
}

function saveMarks() {
  const all = readSetting(STORE, {});
  const now = Date.now();
  for (const [name, found] of Object.entries(all)) if (!(now - found.at < KEEP_MS)) delete all[name];
  for (const item of run.items) {
    const kind = run.marks.get(key(item));
    if (kind) all[key(item)] = { k: kind, at: now };
    else delete all[key(item)];
  }
  writeSetting(STORE, all);
}

// The saved marks of ``items`` are dropped (their step screen is gone).
function forget(items) {
  const all = readSetting(STORE, {});
  for (const item of items) delete all[key(item)];
  writeSetting(STORE, all);
}

const marked = (kind) => run.items.filter((item) => run.marks.get(key(item)) === kind.id);

// --- the screen ----------------------------------------------------------------------------------------------------

function draw() {
  const { items, index, marks } = run;
  const item = items[index];
  const here = marks.get(key(item));
  const media = mediaElement(item);
  const picture = el("div", { class: "step-picture", role: "button", tabindex: "0", "aria-label": "Zoom the picture" }, [media]);
  const zoom = () => picture.classList.toggle("zoomed");
  picture.addEventListener("click", zoom);
  picture.addEventListener("keydown", (event) => (event.key === "Enter" || event.key === " ") && (event.preventDefault(), zoom()));
  const back = button("‹ Back", () => move(-1), { "data-step": "back" });
  back.disabled = index === 0;
  run.node.replaceChildren(
    el("div", { class: "step-head" }, [
      button("‹", leave, { "aria-label": "Leave step through", class: "step-leave" }),
      el("span", { class: "grow", role: "status", text: `${index + 1} / ${items.length} · ${marks.size} marked` }),
      soundButtonFor(item, media), // in the head: a tap on the picture zooms it
      button("Done", openDone, { class: "primary", "data-step": "done" }),
    ].filter(Boolean)),
    picture,
    el(
      "div",
      { class: "step-marks", role: "group", "aria-label": "Mark this picture" },
      run.kinds.map((kind) => button(kind.mark, () => mark(kind.id), { "data-kind": kind.id, "aria-pressed": String(here === kind.id) })),
    ),
    el("div", { class: "step-nav" }, [back, button("No action ›", () => mark(""), { "data-step": "skip" })]),
  );
  prefetch(items.slice(index + 1, index + 1 + PREFETCH));
}

function move(by) {
  const next = run.index + by;
  if (next < 0 || next >= run.items.length) return false;
  run.index = next;
  draw();
  return true;
}

// A tap marks (or, with no kind, takes the mark away) and goes on to the next picture.
function mark(kind) {
  const name = key(run.items[run.index]);
  if (kind) run.marks.set(name, kind);
  else run.marks.delete(name);
  run.plan = null; // the fixes' shared reference counts what is marked now
  saveMarks();
  if (!move(1)) {
    draw();
    toast("That was the last picture. Press Done to go on.");
  }
}

// Also on a new screen (route:start): the step screen ends with the screen it was opened on.
export function leave() {
  if (!run) return;
  document.removeEventListener("keydown", escape);
  document.body.classList.remove("stepping");
  run.node.remove();
  run = null;
}

function escape(event) {
  if (event.key !== "Escape" || !run) return;
  if (document.getElementById("sheet")) closeSheet();
  else leave();
}

// --- Done: each kind to its own sheet --------------------------------------------------------------------------------

// The fixes of one stepping are one Review batch: one id, each kind's pictures at its own place inside the count.
function reference(kind) {
  if (!run.plan) {
    const offsets = {};
    let count = 0;
    for (const fix of KINDS.filter((one) => one.fix)) {
      offsets[fix.id] = count;
      count += marked(fix).length;
    }
    run.plan = { id: newId(), offsets, count };
  }
  return { id: run.plan.id, offset: run.plan.offsets[kind.id], count: run.plan.count };
}

// ``done`` of a kind's sheet: the pictures it queued are no longer marked (all of them when it does not say); one
// refused, unticked or left out keeps its mark.
// The step screen is where it left off.
// ``late``: the kind's sheet was closed before the answers came, so no sheet is closed and the screen is not ended.
function queued(mine) {
  const mineRun = run;
  return (done = mine, _not, late = false) => {
    const taken = new Set(done.map(key));
    const gone = mine.filter((item) => taken.has(key(item)));
    if (run !== mineRun) return forget(gone); // the step screen was left meanwhile: only the saved marks
    for (const item of gone) run.marks.delete(key(item));
    saveMarks();
    if (late) return draw();
    closeSheet();
    if (!run.marks.size) {
      const { done } = run;
      leave();
      done();
    } else draw();
  };
}

function open(kind) {
  const mine = marked(kind);
  const finished = queued(mine);
  if (kind.fix) {
    const found = sort(mine, kind.id);
    if (!found.use.length) return toast(`Nothing to do: ${whyLess(found) || "none left"}`);
    return openFixSheet(kind.id, found.use, finished, reference(kind));
  }
  if (kind.id === "tweak") return openTweakSheet(mine, finished);
  const entry = slots.render("select.actions", { items: mine, total: mine.length, place: "step" }).find((one) => one.id === "make_clips");
  if (!entry) return toast("The PC does not make clips of many pictures now");
  return entry.run({ items: mine, done: finished });
}

function openDone() {
  const counts = run.kinds.map((kind) => ({ kind, count: marked(kind).length })).filter((entry) => entry.count);
  counts.sort((a, b) => b.count - a.count);
  if (!counts.length) {
    return sheet(
      el("h2", { text: "Nothing marked yet" }),
      el("p", { class: "muted", text: "Tap Face, Hands, Both, Edit prompt or Clip to mark a picture." }),
      el("div", { class: "sheet-actions" }, [button("Keep stepping", closeSheet, { class: "primary" })]),
    );
  }
  const rows = counts.map(({ kind, count }) => {
    const row = button("", () => open(kind), { class: "do-entry", "data-kind": kind.id });
    row.append(el("span", { text: label(kind) }), el("span", { class: "muted", text: plural(count, "picture") }));
    if (kind.fix) {
      const less = whyLess(sort(marked(kind), kind.id));
      if (less) row.append(el("span", { class: "muted do-note", text: less }));
    }
    return row;
  });
  const total = counts.reduce((sum, entry) => sum + entry.count, 0);
  sheet(
    el("h2", { text: `${total} marked` }),
    el("p", { class: "step-counts", text: counts.map(({ kind, count }) => `${short(kind)} ${count}`).join(" · ") }),
    el("p", { class: "muted", text: "Each kind opens its own options and summary. Nothing is queued until you press Queue there; a kind you leave keeps its marks." }),
    ...rows,
    el("p", { class: "muted", text: `${plural(run.items.length - total, "picture")} not marked.` }),
    el("div", { class: "sheet-actions" }, [button("Keep stepping", closeSheet)]),
  );
}

// --- the entry point -----------------------------------------------------------------------------------------------

export function openStep(items, done) {
  leave();
  closeSheet(); // the Do ▾ sheet it was chosen from
  const kinds = offered(items);
  if (!items.length || !kinds.length) return toast("The PC offers nothing to do with these yet");
  const marks = loadMarks(items, kinds);
  const first = items.findIndex((item) => !marks.has(key(item)));
  const node = el("div", { class: "step", role: "dialog", "aria-label": "Step through" });
  run = { items, index: first < 0 ? 0 : first, marks, kinds, done, plan: null, node };
  document.body.append(node);
  document.body.classList.add("stepping");
  document.addEventListener("keydown", escape);
  draw();
}

// The select.actions contribution: Step through, once there is something to mark a picture for.
export function stepEntries({ items }) {
  const pictures = items.filter((item) => item.kind === "image");
  if (!pictures.length || !offered(pictures).length) return [];
  const clips = items.length - pictures.length;
  return [
    {
      id: "step",
      step: true, // the button of a screen with nothing selected finds it by this
      label: "Step through ›",
      applies: pictures.length,
      note: clips ? `${clips} ${clips === 1 ? "is a clip" : "are clips"}` : "",
      run: ({ done }) => openStep(pictures, done),
    },
  ];
}
