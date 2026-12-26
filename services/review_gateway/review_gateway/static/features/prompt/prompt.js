// The prompt editor: the picture's full prompt and negative prompt with the settings under them, Regenerate or Rework,
// or an instruction for a Klein, Ideogram 4.6 or Qwen edit of this exact picture.
// The PC compiles and decides. The one request flow (core/flow.js) shows its summary with the prompt diff; only "Queue"
// admits it.
// With the PC away the same editor saves the request to wait. Everything from the server is put on screen as text.

import { api, idempotencyKey } from "../../core/api.js";
import { pcAway, sendRequest, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { refreshSection, refusalText, settingsFor } from "../../core/catalog.js";
import { settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { draftId, draftLine, dropDraft, heldDraft, keepDraft, keepText } from "../../core/drafts.js";
import { backButton, checkButton, checkWithPc, notSent, stepLine } from "../../core/flow.js";
import { withInfo } from "../../core/helpinfo.js";
import { t } from "../../core/labels.js";
import { loraPicker } from "../../core/lorapicker.js";
import { ENGINE, engineEntry, kleinEngine, kleinSettings } from "./kleinengine.js";
import { ACTION, alreadyWaiting, keepPrompts, keptPrompts, queueLater } from "./store.js";

// A PC that is there answers within seconds; after this long the phone offers not to wait for it.
const OFFER_AFTER_MS = 10000;
const MODES = {
  regenerate: "Regenerate",
  rework: "Rework this picture",
  klein_edit: "Edit with Klein",
  edit: "Edit with Ideogram 4.6",
  qwen_edit: "Edit with Qwen",
};
const EDITS = new Set(["klein_edit", "edit", "qwen_edit"]); // an instruction for this exact picture
const HELP = { klein_edit: "image.edit.klein", edit: "image.edit.ideogram", qwen_edit: "image.edit.qwen" };
const ABOUT = {
  regenerate: "A fresh picture from the same settings and seed, with your prompt.",
  rework: "img2img of this picture with your prompt; it keeps the composition.",
  klein_edit: "Klein changes this exact picture as you say.",
  edit: "Ideogram 4.6 changes this exact picture as you say.",
  qwen_edit: "Qwen changes this exact picture as you say.",
};
const LIMITS = { positive: 4000, negative: 2000 };
const NAMES = { positive: "Prompt", negative: "Negative prompt" };
// An edit takes an instruction, not the picture's prompt: neither box's words belong in the other.
const crosses = (from, to) => EDITS.has(from) !== EDITS.has(to);
// So each kind of words is set aside when the other kind's box is shown (``state.parked``), and comes back with it.
const kindOf = (mode) => (EDITS.has(mode) ? "instruction" : "prompt");
// Back to the editor as it was, where there is one: a sheet that only says what went wrong must not cost the words.
const backTo = (state) => (state.form ? [backButton(() => editor(state))] : []);
const OWN = new Set(["mode", "positive", "negative", ENGINE]); // drawn by this editor, not by the settings form

const button = (text, onclick, primary = false) =>
  el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });
const actions = (...buttons) => el("div", { class: "sheet-actions" }, buttons);
const heading = (text = "Edit prompt") => el("h2", { text });

function say(title, text, ...buttons) {
  return sheet(heading(title), el("p", { text }), actions(...buttons, button("Close", closeSheet, !buttons.length)));
}

const without = (set) => set && { ...set, settings: set.settings.filter((entry) => !OWN.has(entry.key)) };

// What the PC's answer to a prepare says the editor starts from (src/app/phone_control/prompt_edit.py), or null.
function answered(item, answer) {
  const set = answer.receipt && answer.receipt.settings;
  const find = (name) => set && set.settings.find((entry) => entry.key === name);
  const [mode, positive, negative] = ["mode", "positive", "negative"].map(find);
  if (!mode || !positive || !negative) return null;
  const found = {
    item,
    away: false,
    mode: mode.default,
    modes: mode.choices.map((choice) => choice.id),
    note: mode.help || "",
    base: { positive: positive.value || "", negative: negative.value || "" },
    editable: negative.editable !== false,
    cut: Boolean(positive.cut || negative.cut),
    form: without(set),
    entry: engineEntry(set),
    hint: set.hint || "",
    resolved: answer.receipt.action_summary && answer.receipt.action_summary.settings_resolved,
  };
  if (!EDITS.has(found.mode)) keepPrompts(item, found);
  return { ...found, words: { ...found.base }, values: {}, parked: {} };
}

// The PC is away: what was last read from it, or empty boxes that keep the picture's own.
function offline(item, from = {}) {
  const sets = { regenerate: without(settingsFor(ACTION)), rework: without(settingsFor(`${ACTION}_rework`)) };
  for (const name of EDITS) sets[name] = without(settingsFor(`${ACTION}_${name}`));
  const entry = engineEntry(settingsFor(`${ACTION}_${from.mode}`));
  if (!sets.regenerate || !sets.rework) {
    return say("Edit prompt", "The PC is away, and it has not offered prompt editing to this phone yet.");
  }
  const kept = keptPrompts(item);
  const mode = sets[from.mode] ? from.mode : "regenerate";
  const edit = EDITS.has(mode);
  const base = kept && !edit ? kept.base : { positive: "", negative: "" };
  editor({
    item,
    away: true,
    mode,
    modes: Object.keys(MODES).filter((name) => sets[name]), // a PC from before the edit has no form for it
    note: edit
      ? "The PC is away. It checks the picture when it is back."
      : kept
      ? "The PC is away. This is the prompt as last read from it."
      : "The PC is away, so this picture's prompt is not on this phone. Type a whole new one, or leave a box empty to keep the picture's own.",
    base,
    editable: kept ? kept.editable : true,
    cut: false,
    form: sets[mode],
    entry,
    klein: from.klein,
    hint: sets[mode].hint || "",
    resolved: null,
    words: { ...base, ...(from.words || {}) },
    values: from.values || {},
    chosen: from.chosen || {},
    parked: from.parked || {},
    reopened: Boolean(from.reopened),
  });
}

// What differs from what the editor started with: nothing else is sent.
function changes(state) {
  const settings = { ...state.values, ...kleinSettings(state) };
  for (const name of Object.keys(NAMES)) {
    if (state.words[name] !== state.base[name]) settings[name] = state.words[name];
  }
  // Away, "Regenerate" left as it is lets the PC rework a picture that cannot be regenerated.
  if (!state.away || state.mode !== "regenerate") settings.mode = state.mode;
  return settings;
}

// AWE-11: what was changed and not sent is kept for this picture (core/drafts.js), so a tap beside the sheet or Back
// does not cost it. The draft is the editor's state; a form nothing was changed in leaves none.
const draftOf = (item) => draftId(item, ACTION);
function keep(state) {
  const aside = [...Object.values(state.parked || {}), ...Object.values(state.chosen || {})];
  if (aside.some((held) => Object.keys(held).length) || Object.keys(changes(state)).some((name) => name !== "mode")) keepDraft(draftOf(state.item), state);
  else dropDraft(draftOf(state.item));
}

// The prompts as edited, for the AI's "Suggest" and "What next?" (PHONE-CONTROL P7).
const editedPrompts = (state) =>
  Object.fromEntries(Object.keys(NAMES).filter((name) => state.words[name] !== state.base[name]).map((name) => [name, state.words[name]]));

// A suggestion for the prompts fills the boxes this editor draws itself; the settings form fills its own fields.
let shown = null; // the editor's state on screen
bus.on("form:apply", ({ target, values = {}, suggestion }) => {
  if (target !== ACTION || !shown) return;
  for (const name of Object.keys(NAMES)) {
    const box = document.querySelector(`#sheet textarea[data-prompt="${name}"]`);
    if (!Object.hasOwn(values, name) || !box || box.disabled) continue;
    box.value = values[name];
    box.dispatchEvent(new Event("input"));
  }
  if (typeof suggestion === "string") shown.suggestion = suggestion;
});

function field(state, name) {
  const input = el("textarea", { maxlength: String(LIMITS[name]), rows: name === "positive" ? "6" : "3", "data-prompt": name });
  input.value = state.words[name];
  if (name === "negative" && !state.editable) input.disabled = true;
  input.addEventListener("input", () => {
    state.words[name] = input.value;
    keep(state);
  });
  return el("label", { class: "prompt-field" }, [
    el("span", { text: EDITS.has(state.mode) ? "What to change" : NAMES[name] }),
    input,
    name === "negative" && !state.editable ? el("span", { class: "muted", text: "This model takes none." }) : null,
  ]);
}

function modeButtons(state, switchTo) {
  return el(
    "div",
    { class: "prompt-modes", role: "group", "aria-label": "How" },
    state.modes.map((mode) =>
      el("button", {
        type: "button",
        text: MODES[mode],
        "data-hook": `prompt.mode-${mode}`,
        "aria-pressed": String(mode === state.mode),
        onclick: () => mode !== state.mode && switchTo(mode),
      }),
    ),
  );
}

function editor(state) {
  const adjust = settingFields(state.form, state.values, {
    changed: () => adjust && (state.values = adjust.read()),
    resolved: state.resolved,
    context: {
      item: state.item,
      action: ACTION,
      for: state.mode === "regenerate" ? ACTION : `${ACTION}_${state.mode}`,
      prompts: () => editedPrompts(state),
    },
  });
  shown = state;
  const error = el("p", { class: "error", role: "alert" });
  const read = () => {
    if (adjust) state.values = adjust.read();
    state.recipe = adjust ? adjust.recipe() : null; // PHONE-CONTROL P5: named for provenance
    if (EDITS.has(state.mode) && state.words.positive.trim() === "") {
      error.textContent = "Say what to change.";
      return null;
    }
    if (state.words.positive.trim() === "" && state.base.positive !== "") {
      error.textContent = "The prompt cannot be empty.";
      return null;
    }
    return changes(state);
  };
  const go = () => {
    const settings = read();
    if (!settings) return;
    if (!state.away) check(state, settings);
    else if (Object.keys(settings).length) (dropDraft(draftOf(state.item)), queueLater(state.item, settings));
    else error.textContent = "Change the prompt or a setting first.";
  };
  // The other mode has its own settings, and may start from another recorded prompt: edited words are kept, and each
  // mode's settings are set aside until it is chosen again (``state.chosen``).
  const switchTo = (mode) => {
    const edited = Object.keys(NAMES).filter((name) => state.words[name] !== state.base[name]);
    const mine = Object.fromEntries(edited.map((name) => [name, state.words[name]]));
    const parked = { ...state.parked, [kindOf(state.mode)]: mine };
    // Across the two kinds the words do not go along; those typed under the other kind earlier come back.
    const words = crosses(state.mode, mode) ? parked[kindOf(mode)] || {} : mine;
    if (adjust) state.values = adjust.read();
    const chosen = { ...state.chosen, [state.mode]: state.values };
    const mineThere = { values: chosen[mode] || {}, chosen, klein: state.klein };
    if (state.away) {
      return offline(state.item, { mode, words: crosses(state.mode, mode) ? words : state.words, parked, ...mineThere });
    }
    ask(state, { settings: { mode } }, "Asking the PC…", (answer) => {
      const next = answered(state.item, answer);
      if (!next) return refused(state, answer);
      editor({ ...next, words: { ...next.words, ...words }, parked, ...mineThere });
    });
  };
  const edit = EDITS.has(state.mode);
  const positive = field(state, "positive");
  const negative = edit ? null : field(state, "negative");
  const boxes = [["positive", positive], ["negative", negative]].filter(([, node]) => node);
  const typed = keepText(`${draftOf(state.item)}#${kindOf(state.mode)}`, Object.fromEntries(boxes.map(([name, node]) => [name, node.querySelector("textarea")])), { base: state.base });
  const startOver = () => (dropDraft(draftOf(state.item)), openEditor(state.item));
  const node = sheet(
    heading(),
    stepLine(0, { away: state.away }),
    state.reopened ? draftLine(startOver) : typed.line,
    state.note ? el("p", { class: "muted", text: state.note }) : null,
    modeButtons(state, switchTo),
    edit ? withInfo(el("p", { class: "muted", text: ABOUT[state.mode] }), HELP[state.mode]) : el("p", { class: "muted", text: ABOUT[state.mode] }),
    edit && state.hint ? el("p", { class: "muted", "data-hook": "prompt.hint", text: state.hint }) : null,
    positive,
    edit ? null : loraPicker(positive.querySelector("textarea"), { name: state.item.info?.model_name || state.item.display?.model || "" }),
    negative,
    state.cut ? el("p", { class: "muted", text: "A prompt is too long to show whole; editing it replaces all of it." }) : null,
    kleinEngine(state),
    adjust && adjust.node,
    alreadyWaiting(state.item) ? el("p", { text: "An edit of this picture is already waiting." }) : null,
    error,
    state.away ? el("p", { class: "muted", text: t("flow.away") }) : null,
    actions(button("Close", closeSheet), checkButton(go, state.away)),
  );
  // A setting, the Klein engine or its second picture: read once the control has taken the change.
  const later = () => setTimeout(() => node.isConnected && (adjust && (state.values = adjust.read()), keep(state)));
  for (const name of ["change", "click"]) node.addEventListener(name, later);
  keep(state);
}

const send = (item, params) =>
  sendRequest({ library_id: item.library_id, sha256: item.sha256, action: ACTION, params, idempotency_key: idempotencyKey() });

const asLeft = ({ words, values, mode, parked, chosen, klein }) => ({ words, values, mode, parked, chosen, klein });

// The prompt as the PC has it, for the editor: ``done`` gets the PC's answer. With no answer the editor for the PC
// being away is offered; nothing is set up yet that could wait.
async function ask(state, params, waiting, done) {
  const node = sheet(heading(), el("p", { class: "muted", text: waiting }), actions(button("Close", closeSheet)));
  const alive = () => document.getElementById("sheet") === node;
  try {
    const { record_id: recordId } = await send(state.item, { step: "prepare", ...params });
    setTimeout(() => {
      if (!alive()) return;
      const leave = async () => {
        await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null); // a prepare admits nothing
        offline(state.item, asLeft(state));
      };
      node.querySelector(".sheet-actions").append(button("Edit it for later", leave, true));
    }, OFFER_AFTER_MS);
    const answer = await waitFor(recordId, alive);
    if (!answer) return;
    if (answer.state === "pending") return say("Edit prompt", t("flow.silent"), ...backTo(state));
    done(answer);
  } catch (error) {
    if (!alive()) return;
    if (!error.status) return offline(state.item, asLeft(state));
    say("Edit prompt", notSent(error), ...backTo(state));
  }
}

function refused(state, answer) {
  const text =
    answer.state === "refused" ? `Not possible: ${refusalText(answer)}` : "The PC needs updating for this.";
  // Back is the editor as it was; before the first answer there is none.
  say("Edit prompt", text, ...backTo(state));
}

function check(state, settings) {
  const named = Object.keys(settings);
  void checkWithPc({
    title: "Edit prompt",
    params: {
      ...(named.length ? { settings } : {}),
      ...(state.suggestion ? { assist: { suggestion_id: state.suggestion } } : {}), // filled from an AI suggestion
      ...(state.recipe ? { recipe: state.recipe } : {}), // PHONE-CONTROL P5: the recipe the form was filled from
    },
    // "Queue" uses the draft up; a refusal or Back draws the editor again, which keeps it again.
    send: (params) => (params.step === "confirm" && dropDraft(draftOf(state.item)), send(state.item, params)),
    // With nothing changed there is nothing to leave waiting.
    later: named.some((name) => name !== "mode") ? () => (dropDraft(draftOf(state.item)), queueLater(state.item, settings)) : null,
    back: () => editor(state),
    refused: (answer) => refused(state, answer),
    done: (_, receipt) => {
      const jobs = (receipt.job_ids || []).length;
      return {
        title: "Edit prompt: queued",
        text: `${jobs} job${jobs === 1 ? "" : "s"} admitted on the PC. The result appears in the inbox once it is published.`,
      };
    },
  });
}

export async function openEditor(item) {
  refreshSection("settings"); // kept for the editor with the PC away
  const node = sheet(heading(), el("p", { class: "muted", text: "Asking the PC for the prompt…" }), actions(button("Close", closeSheet)));
  const away = await pcAway();
  if (document.getElementById("sheet") !== node) return;
  const held = heldDraft(draftOf(item));
  if (held) return reopen(item, held, away);
  if (away) return offline(item);
  const empty = { item, words: undefined, values: {} };
  ask(empty, {}, "Asking the PC for the prompt…", (answer) => {
    const state = answered(item, answer);
    if (!state) return refused(empty, answer);
    editor(state);
  });
}

// The form as it was left. A draft made with the PC away and opened with it back is put on the PC's fresh answer
// (only what was changed); one made with the PC there and opened with it away goes on the away editor.
function reopen(item, held, away) {
  const { words, values, mode, parked, chosen, klein } = held;
  if (away && !held.away) return offline(item, { ...asLeft(held), reopened: true });
  if (away || !held.away) return editor({ ...held, reopened: true });
  const mine = Object.fromEntries(Object.keys(NAMES).filter((name) => words[name] !== held.base[name]).map((name) => [name, words[name]]));
  ask(held, { settings: { mode } }, "Asking the PC for the prompt…", (answer) => {
    const next = answered(item, answer);
    if (!next) return refused(held, answer);
    editor({ ...next, words: { ...next.words, ...mine }, values, parked, chosen, klein, reopened: true });
  });
}
