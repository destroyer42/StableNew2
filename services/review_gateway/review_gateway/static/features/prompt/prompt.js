// The prompt editor: the picture's full prompt and negative prompt with the settings under them, Regenerate or Rework.
// The PC compiles and decides. "Check the changes" shows its summary with the prompt diff; only "Queue" admits it.
// With the PC away the same editor saves the request to wait. Everything from the server is put on screen as text.

import { api, idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { refreshSection, refusalText, settingsFor } from "../../core/catalog.js";
import { settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { ACTION, alreadyWaiting, keepPrompts, keptPrompts, pcAway, queueLater } from "./store.js";

// A PC that is there answers within seconds; after this long the phone offers not to wait for it.
const OFFER_AFTER_MS = 10000;
const MODES = { regenerate: "Regenerate", rework: "Rework this picture" };
const ABOUT = {
  regenerate: "A fresh picture from the same recipe and seed, with your prompt.",
  rework: "img2img of this picture with your prompt; it keeps the composition.",
};
const LIMITS = { positive: 4000, negative: 2000 };
const NAMES = { positive: "Prompt", negative: "Negative prompt" };
const OWN = new Set(["mode", "positive", "negative"]); // drawn by this editor, not by the settings form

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
    resolved: answer.receipt.action_summary && answer.receipt.action_summary.settings_resolved,
  };
  keepPrompts(item, found);
  return { ...found, words: { ...found.base }, values: {} };
}

// The PC is away: what was last read from it, or empty boxes that keep the picture's own.
function offline(item, from = {}) {
  const sets = { regenerate: without(settingsFor(ACTION)), rework: without(settingsFor(`${ACTION}_rework`)) };
  if (!sets.regenerate || !sets.rework) {
    return say("Edit prompt", "The PC is away, and it has not offered prompt editing to this phone yet.");
  }
  const kept = keptPrompts(item);
  const base = kept ? kept.base : { positive: "", negative: "" };
  const mode = from.mode || "regenerate";
  editor({
    item,
    away: true,
    mode,
    modes: Object.keys(MODES),
    note: kept
      ? "The PC is away. This is the prompt as last read from it."
      : "The PC is away, so this picture's prompt is not on this phone. Type a whole new one, or leave a box empty to keep the picture's own.",
    base,
    editable: kept ? kept.editable : true,
    cut: false,
    form: sets[mode],
    resolved: null,
    words: from.words || { ...base },
    values: from.values || {},
  });
}

// What differs from what the editor started with: nothing else is sent.
function changes(state) {
  const settings = { ...state.values };
  for (const name of Object.keys(NAMES)) {
    if (state.words[name] !== state.base[name]) settings[name] = state.words[name];
  }
  // Away, "Regenerate" left as it is lets the PC rework a picture that cannot be regenerated.
  if (!state.away || state.mode === "rework") settings.mode = state.mode;
  return settings;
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
  input.addEventListener("input", () => (state.words[name] = input.value));
  return el("label", { class: "prompt-field" }, [
    el("span", { text: NAMES[name] }),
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
      for: state.mode === "rework" ? `${ACTION}_rework` : ACTION,
      prompts: () => editedPrompts(state),
    },
  });
  shown = state;
  const error = el("p", { class: "error", role: "alert" });
  const read = () => {
    if (adjust) state.values = adjust.read();
    state.recipe = adjust ? adjust.recipe() : null; // PHONE-CONTROL P5: named for provenance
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
    else if (Object.keys(settings).length) queueLater(state.item, settings);
    else error.textContent = "Change the prompt or a setting first.";
  };
  // The other mode has its own settings, and may start from another recorded prompt: edited words are kept.
  const switchTo = (mode) => {
    const edited = Object.keys(NAMES).filter((name) => state.words[name] !== state.base[name]);
    const words = Object.fromEntries(edited.map((name) => [name, state.words[name]]));
    if (state.away) return offline(state.item, { mode, words: state.words });
    ask(state, { mode }, "Asking the PC…", (answer) => {
      const next = answered(state.item, answer);
      if (!next) return refused(state, answer);
      editor({ ...next, words: { ...next.words, ...words } });
    });
  };
  sheet(
    heading(),
    state.note ? el("p", { class: "muted", text: state.note }) : null,
    modeButtons(state, switchTo),
    el("p", { class: "muted", text: ABOUT[state.mode] }),
    field(state, "positive"),
    field(state, "negative"),
    state.cut ? el("p", { class: "muted", text: "A prompt is too long to show whole; editing it replaces all of it." }) : null,
    adjust && adjust.node,
    alreadyWaiting(state.item) ? el("p", { text: "An edit of this picture is already waiting." }) : null,
    error,
    state.away ? el("p", { class: "muted", text: "The PC checks this when it is back and queues it with any warnings." }) : null,
    actions(button("Cancel", closeSheet), button(state.away ? "Queue when the PC is back" : "Check the changes", go, true)),
  );
}

// One prepare: ``done`` gets the PC's answer. A PC that does not answer leaves the way to queue it for later.
async function ask(state, settings, waiting, done) {
  const node = sheet(heading(), el("p", { class: "muted", text: waiting }), actions(button("Close", closeSheet)));
  const alive = () => document.getElementById("sheet") === node;
  // With nothing changed there is nothing to leave waiting: the editor for the PC being away is offered instead.
  const changed = Object.keys(settings).some((name) => name !== "mode");
  const later = () => {
    if (changed) queueLater(state.item, settings);
    else offline(state.item, { words: state.words });
  };
  const params = {
    step: "prepare",
    ...(Object.keys(settings).length ? { settings } : {}),
    ...(state.suggestion ? { assist: { suggestion_id: state.suggestion } } : {}), // filled from an AI suggestion
    ...(state.recipe ? { recipe: state.recipe } : {}), // PHONE-CONTROL P5: the recipe the form was filled from
  };
  try {
    const { record_id: recordId } = await sendRequest({
      library_id: state.item.library_id,
      sha256: state.item.sha256,
      action: ACTION,
      params,
      idempotency_key: idempotencyKey(),
    });
    setTimeout(() => {
      if (!alive()) return;
      const leave = async () => {
        await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null); // a prepare admits nothing
        later();
      };
      const text = changed ? "Queue when the PC is back" : "Edit it for later";
      node.querySelector(".sheet-actions").append(button(text, leave, true));
    }, OFFER_AFTER_MS);
    const answer = await waitFor(recordId, alive);
    if (!answer) return;
    if (answer.state === "pending") return say("Edit prompt", "The PC has not answered yet. It may be off; ask again later.");
    done(answer, recordId);
  } catch (error) {
    if (!alive()) return;
    if (!error.status) return offline(state.item, { words: state.words, values: state.values, mode: state.mode });
    say("Edit prompt", error.status === 429 ? "Too many requests from this phone for now." : `Not sent: ${error.code}.`);
  }
}

function refused(state, answer) {
  const text =
    answer.state === "refused" ? `Not possible: ${refusalText(answer)}` : "StableNew on the PC needs updating for this.";
  // Back is the editor as it was; before the first answer there is none.
  say("Edit prompt", text, ...(state.form ? [button("Back", () => editor(state), true)] : []));
}

function check(state, settings) {
  ask(state, settings, "Asking the PC for a summary…", (answer, recordId) => {
    if (answer.state !== "applied" || !answer.receipt.action_summary) return refused(state, answer);
    summary(state, recordId, answer.receipt.action_summary);
  });
}

function summary(state, recordId, shown, note = "") {
  const queue = button(
    "Queue",
    async () => {
      queue.disabled = true;
      const alive = () => document.getElementById("sheet") === node;
      try {
        const { record_id: confirmId } = await sendRequest({
          library_id: state.item.library_id,
          sha256: state.item.sha256,
          action: ACTION,
          params: { step: "confirm", prepared_record: recordId, summary_revision: shown.revision },
          idempotency_key: idempotencyKey(),
        });
        node.querySelector(".sheet-actions").replaceChildren(
          el("p", { class: "muted", text: "Waiting for the PC…" }),
          button("Close", closeSheet),
        );
        const answer = await waitFor(confirmId, alive);
        if (!answer) return;
        const again = answer.receipt && answer.receipt.action_summary;
        if (answer.state === "refused" && answer.reason_code === "summary_changed" && again) {
          return summary(state, confirmId, again, "The PC's summary changed. Check it again.");
        }
        if (answer.state === "pending") return say("Edit prompt", "The PC has not answered yet. It keeps the request.");
        if (answer.state !== "applied") return refused(state, answer);
        const jobs = (answer.receipt.job_ids || []).length;
        say(
          "Edit prompt: queued",
          `${jobs} job${jobs === 1 ? "" : "s"} admitted on the PC. The result appears in the inbox once it is published.`,
        );
      } catch (error) {
        if (alive()) say("Edit prompt", `Not sent: ${error.code || "no connection"}.`);
      }
    },
    true,
  );
  const node = sheet(
    note ? el("p", { class: "error", text: note }) : null,
    ...summaryView(shown),
    actions(button("Back", () => editor(state)), queue),
  );
}

export async function openEditor(item) {
  refreshSection("settings"); // kept for the editor with the PC away
  const node = sheet(heading(), el("p", { class: "muted", text: "Asking the PC for the prompt…" }), actions(button("Close", closeSheet)));
  const away = await pcAway();
  if (document.getElementById("sheet") !== node) return;
  if (away) return offline(item);
  const empty = { item, words: undefined, values: {} };
  ask(empty, {}, "Asking the PC for the prompt…", (answer) => {
    const state = answered(item, answer);
    if (!state) return refused(empty, answer);
    editor(state);
  });
}
