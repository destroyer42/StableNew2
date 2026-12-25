// CTW-1: one character's walkthrough, the same the PC's Character Training tab draws (src/characters/coaching.py): the
// step bar, what the coach says, the checklist and the one next action. The first step chooses what is trained, saved
// after "Check with the PC"; step 2 holds the reference pictures (reference.js) and step 3 the angles (angles.js); the pictures and rate steps show the picture plan (pictures.js). A step that cannot be done yet says so in words.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet, el } from "../../core/dom.js";
import { checkButton, checkWithPc } from "../../core/flow.js";
import { anglesNodes, anglesOf, MAKE_ANGLES, openSitting } from "./angles.js";
import { picturesNodes, PICTURE_ACTIONS, sittingOf, viewOf } from "./pictures.js";
import { referenceNodes, takesReference } from "./reference.js";

const CONTROL = "character_plan";
const MARKS = { done: "✓", waiting_for_owner: "!", running: "…", failed: "✕", cancelled: "✕", not_needed: "–" };

const heading = (text) => el("h3", { text });
const muted = (text) => el("p", { class: "muted", text });

function bar(steps, walk, at, open) {
  return el("ol", { class: "character-bar", hook: "characters.bar" },
    steps.map((step, index) => {
      const { state, label } = walk.steps[index];
      return el("li", {}, [
        el("button", {
          type: "button",
          hook: `characters.bar.${step.id}`,
          class: index + 1 === walk.current ? "now" : "",
          "aria-label": `Step ${index + 1}, ${step.title}: ${label}`,
          ...(index + 1 === at ? { "aria-current": "step" } : {}),
          text: `${MARKS[state] || index + 1} ${step.short}`,
          onclick: () => open(index + 1),
        }),
      ]);
    }),
  );
}

function checklist(gate) {
  if (!gate.length) return [];
  return [
    heading("Checklist"),
    el("ul", { class: "character-gate", hook: "characters.gate" },
      gate.map((line) => {
        const needed = line.blocks && !line.ok ? " (needed to go on)" : "";
        return el("li", { class: line.ok ? "ok" : "open", text: `${line.ok ? "✓" : "○"} ${line.text}${needed}` });
      }),
    ),
  ];
}

// The one thing to do now. What the phone cannot do is said, not offered as a button.
function nextAction(one, handlers, shown, stepId) {
  const { walk } = one;
  const { next } = walk;
  const pictures = PICTURE_ACTIONS.includes(next.id);
  const angles = next.id === MAKE_ANGLES;
  const training = walk.steps[4]?.state === "waiting_for_owner" ? sittingOf(one.id) : "";
  const task = walk.current === 3 ? anglesOf(one.id)?.task : training;
  const rate = next.id === "rate" && next.button;
  const go = () => openSitting(task, handlers);
  return el("div", { class: "character-next", hook: "characters.next" }, [
    heading("Next"),
    rate
      ? el("button", { type: "button", class: "wide primary", hook: "characters.rate", text: next.label, onclick: go })
      : el("p", {}, [el("strong", { text: next.label })]),
    next.text ? muted(next.text) : null,
    pictures && !shown && viewOf(one.id)
      ? el("button", {
          type: "button",
          class: "wide",
          hook: "characters.pictures.open",
          text: "Open this step",
          onclick: () => handlers.open(walk.current),
        })
      : null,
    angles && stepId !== "angles" && anglesOf(one.id)
      ? el("button", { type: "button", class: "wide", hook: "characters.angles.open", text: "Open this step", onclick: () => handlers.open(3) })
      : null,
    (pictures && !viewOf(one.id)) || (angles && !anglesOf(one.id)) ? muted("Do this on the PC: Character Training.") : null,
    next.id === "edit_character" && takesReference() && stepId !== "reference"
      ? el("button", { type: "button", class: "wide", hook: "characters.reference.open", text: "Open this step", onclick: () => handlers.open(2) })
      : null,
    next.id === "edit_character" && !takesReference() ? muted("Do this on the PC: Character Training, Edit character.") : null,
  ]);
}

function option(type, name, item, checked, onchange) {
  const input = el("input", { type, name, value: item.id, hook: `characters.${name}.${item.id}`, onchange });
  input.checked = checked;
  input.disabled = item.later || item.fixed;
  const tail = item.later ? " (later)" : item.fixed ? " (always)" : "";
  return el("label", {}, [
    input,
    el("span", {}, [el("span", { text: `${item.label}${tail}` }), item.about ? el("span", { class: "muted", text: item.about }) : null]),
  ]);
}

const same = (one, other) => [...one].sort().join() === [...other].sort().join();

// Step 1. ``again(message)`` draws the character again; ``saved(revision)`` waits for the PC's new list.
function choices(one, coach, { again, saved, close }) {
  const { walk } = one;
  const check = checkButton(() => ask());
  const picked = (name) => [...form.querySelectorAll(`input[name="${name}"]:checked`)].map((input) => input.value);
  const changed = () => {
    check.disabled = picked("use")[0] === walk.use && same(picked("focus"), walk.focus);
  };
  const group = (text, type, name, items, on) =>
    el("fieldset", { class: "character-choice" }, [
      el("legend", { text }),
      ...items.map((item) => option(type, name, item, on(item.id), changed)),
    ]);
  const form = el("div", { hook: "characters.choices" }, [
    group("Type", "radio", "type", coach.types, (id) => id === walk.type),
    group("What it must learn", "checkbox", "focus", coach.focus, (id) => walk.focus.includes(id)),
    group("Where you will use it", "radio", "use", coach.uses, (id) => id === walk.use),
    el("div", { class: "sheet-actions", "data-top": "" }, [check]),
  ]);
  const ask = () => {
    const params = { character: one.id, revision: walk.revision, focus: picked("focus"), use: picked("use")[0] };
    const back = (message = "") => {
      closeSheet();
      again(message);
    };
    close();
    checkWithPc({
      title: one.name,
      params,
      send: (body) => sendRequest({ control: CONTROL, target: {}, params: body, idempotency_key: idempotencyKey() }),
      back,
      refused: (answer) => back(refusalText(answer)),
      done: (_summary, receipt) => {
        saved(receipt?.result?.[CONTROL]?.revision);
        return {
          title: one.name,
          text: "Saved. Nothing runs; the next steps use it.",
          buttons: [el("button", { type: "button", hook: "characters.again", text: "Back to the character", onclick: () => back() })],
        };
      },
    });
  };
  changed();
  return form;
}

// Everything between the character's name and the Back and Close buttons. ``at`` is the step that is looked at.
export function walkNodes(one, coach, at, handlers) {
  const { walk } = one;
  const step = coach.steps[at - 1];
  const here = walk.steps[at - 1];
  const onPictures = (step.id === "pictures" || step.id === "rate") && walk.steps[1].state === "done";
  return [
    muted(walk.place),
    bar(coach.steps, walk, at, handlers.open),
    el("h3", { hook: "characters.step.title", text: `${at}. ${step.title}` }),
    el("p", { hook: "characters.step.state", text: here.label }),
    here.note ? muted(here.note) : null,
    el("div", { class: "character-coach", hook: "characters.coach" }, step.coach.map((text) => el("p", { text }))),
    step.advice ? el("div", { class: "character-coach", hook: "characters.advice" }, [heading("AI advice"), el("p", { text: step.advice })]) : null,
    step.id === "type" ? choices(one, coach, handlers) : null,
    ...checklist(here.gate),
    nextAction(one, handlers, onPictures, step.id),
    ...(step.id === "reference" ? referenceNodes(one, handlers) : []),
    ...(step.id === "angles" ? anglesNodes(one, handlers) : []),
    ...(onPictures ? picturesNodes(one, handlers) : []),
  ];
}
