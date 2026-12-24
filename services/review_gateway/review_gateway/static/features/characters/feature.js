// CHAR-TRAIN-2B and CTW-1: "Characters" under More. The PC's characters and, for each, the training walkthrough
// (walk.js): the steps, what the coach says, what is missing and what to do next. A character is started and gets its
// reference pictures here (reference.js), what is trained is chosen here, the training pictures are planned and queued
// here (pictures.js), as are the angle pictures (angles.js), and rating goes to To Rate; the rest is the PC's. From an older PC or gateway, and for a
// character without a walk, it is the six training steps, read only: a step the app cannot do yet says why. With no
// "characters" section (an older PC, or the gateway's feature off) the row is not shown.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { ANGLES } from "./angles.js";
import { PICTURES, PICTURE_SET } from "./pictures.js";
import { REFERENCE, newCharacterNodes, referenceOf, takesReference } from "./reference.js";
import { walkNodes } from "./walk.js";

const NAME = "characters";
const PANEL = "characters-sheet";
const SAVED_TRIES = 15; // the PC sends its new list within seconds of a save
const list = () => section(NAME)?.body?.characters || null;
const coach = () => section(NAME)?.body?.coach || null;
const found = (id) => (list() || []).find((one) => one.id === id);

const close = () => document.getElementById(PANEL)?.remove();

// The character's place in the walkthrough and what to do next; its steps done and state from an older PC.
const said = (one) => (one.walk && coach() ? `${one.walk.place} · ${one.walk.next.label}` : `${progress(one)} · ${one.state}`);

// After a save: the list is read again until it holds what was saved, so that the character opens as it is now.
async function untilSaved(id, revision) {
  for (let left = SAVED_TRIES; left; left -= 1) {
    await Promise.all([NAME, REFERENCE, ANGLES].map((name) => refreshSection(name, 0)));
    const seen = Math.min(found(id)?.walk?.revision ?? 0, takesReference() ? (referenceOf(id)?.revision ?? 0) : Infinity);
    if (seen >= revision) return;
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}

// After a plan, a switch or a batch: the PC sends its new list by itself; it is read until it is another one.
async function untilChanged() {
  const revisions = () => [PICTURES, PICTURE_SET, ANGLES].map((name) => section(name)?.revision).join();
  const before = revisions(); // a training folder changes only the set
  for (let left = SAVED_TRIES; left; left -= 1) {
    await Promise.all([PICTURES, PICTURE_SET, ANGLES, NAME].map((name) => refreshSection(name, 0)));
    if (revisions() !== before) return;
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}

function showWalk(one, at, message = "") {
  render([
    el("h2", { text: one.name }),
    message ? el("p", { class: "error", hook: "characters.refused", text: message }) : null,
    ...walkNodes(one, coach(), at, {
      close,
      open: (number) => showWalk(one, number),
      again: (why) => showCharacter(one.id, at, why),
      saved: (revision) => void untilSaved(one.id, revision),
      changed: () => void untilChanged(),
    }),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", hook: "characters.back", text: "Back", onclick: showList }),
      el("button", { type: "button", text: "Close", onclick: close }),
    ]),
  ]);
}

const progress = (one) => `${one.done} of ${one.total}`;

function stepRow(step) {
  const lines = [
    el("span", { class: "setting-name", text: step.title }),
    el("span", { hook: "characters.step.state", text: step.label }),
  ];
  const note = step.available ? step.detail : step.reason;
  if (note) lines.push(el("span", { class: "muted", text: note }));
  return el("li", { hook: `characters.step.${step.id}` }, lines);
}

function showCharacter(id, at = 0, message = "") {
  const one = found(id);
  if (!one) return showList();
  if (one.walk && coach()) return showWalk(one, at || one.walk.current, message);
  if (!one.steps.length)
    return render([
      el("h2", { text: one.name }),
      el("p", { class: "muted", hook: "characters.hidden", text: "Turn SFW mode off on the PC to open this character." }),
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", hook: "characters.back", text: "Back", onclick: showList }),
        el("button", { type: "button", text: "Close", onclick: close }),
      ]),
    ]);
  render([
    el("h2", { text: one.name }),
    el("p", { class: "muted", text: `${progress(one)} steps done · ${one.state}` }),
    el("ul", { class: "character-steps", hook: "characters.steps" }, one.steps.map(stepRow)),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", hook: "characters.back", text: "Back", onclick: showList }),
      el("button", { type: "button", text: "Close", onclick: close }),
    ]),
  ]);
}

// CTW-2: start a character here. The list holds it as soon as the PC has sent its new one.
function showNew(message = "", draft = null) {
  let made = "";
  render([
    el("h2", { text: "New character" }),
    message ? el("p", { class: "error", hook: "characters.refused", text: message }) : null,
    ...newCharacterNodes({
      close,
      draft,
      again: showNew,
      list: () => (found(made) ? showCharacter(made) : showList()),
      saved: ({ character, revision }) => {
        made = character || "";
        void untilSaved(made, revision);
      },
    }),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", hook: "characters.back", text: "Back", onclick: showList }),
      el("button", { type: "button", text: "Close", onclick: close }),
    ]),
  ]);
}

function showList() {
  const all = list() || [];
  render([
    el("h2", { text: "Characters" }),
    all.length
      ? el(
          "ul",
          { class: "character-list", hook: "characters.list" },
          all.map((one) =>
            el("li", {}, [
              el("button", {
                type: "button",
                class: "wide",
                hook: `characters.open.${one.id}`,
                text: `${one.name} · ${said(one)}`,
                onclick: () => showCharacter(one.id),
              }),
            ]),
          ),
        )
      : el("p", { class: "muted", text: takesReference() ? "No characters yet." : "No characters yet. Make one on the PC." }),
    takesReference()
      ? el("button", { type: "button", class: "wide primary", hook: "characters.new", text: "New character", onclick: () => showNew() })
      : null,
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Close", onclick: close })]),
  ]);
}

function render(children) {
  close();
  const node = el("div", { id: PANEL, class: "sheet", role: "dialog", "aria-modal": "true" }, [
    el("div", { class: "sheet-body" }, children),
  ]);
  node.addEventListener("click", (event) => {
    if (event.target === node) close();
  });
  document.body.append(node);
}

const row = () =>
  list() && canQueue()
    ? el("button", {
        type: "button",
        class: "wide",
        hook: "characters.row",
        text: `Characters · ${list().length}`,
        onclick: showList,
      })
    : null;

async function sync() {
  await loadScopes();
  if (canQueue()) await Promise.all([NAME, PICTURES, PICTURE_SET, REFERENCE, ANGLES].map((name) => refreshSection(name)));
}

export default {
  id: "characters",
  order: 77, // after the OpenPose poses row (76)
  start({ bus, slots }) {
    slots.contribute("more.rows", () => ({ group: "pc", row: row() }));
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
