// CHAR-TRAIN-2B: "Characters" under More. The PC's characters and, for each, its six training steps with where each
// stands ("Training stills", "Waiting for you"). Read only: nothing here creates, edits, starts or rates anything;
// rating goes to To Rate. A step the app cannot do yet says "Not available yet" and why, never a button that does
// nothing. With no "characters" section (an older PC, or the gateway's feature off) the row is not shown.

import { refreshSection, section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { canQueue, loadScopes } from "../../core/session.js";

const NAME = "characters";
const PANEL = "characters-sheet";
const list = () => section(NAME)?.body?.characters || null;

const close = () => document.getElementById(PANEL)?.remove();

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

function showCharacter(id) {
  const one = (list() || []).find((found) => found.id === id);
  if (!one) return showList();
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

function showList() {
  const found = list() || [];
  render([
    el("h2", { text: "Characters" }),
    found.length
      ? el(
          "ul",
          { class: "character-list", hook: "characters.list" },
          found.map((one) =>
            el("li", {}, [
              el("button", {
                type: "button",
                class: "wide",
                hook: `characters.open.${one.id}`,
                text: `${one.name} · ${progress(one)} · ${one.state}`,
                onclick: () => showCharacter(one.id),
              }),
            ]),
          ),
        )
      : el("p", { class: "muted", text: "No characters yet. Make one on the PC." }),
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
  if (canQueue()) await refreshSection(NAME);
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
