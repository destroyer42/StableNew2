// The action row, its words and pickers, the PC's summary and the receipt (RG-140).

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import {
  ACTIONS,
  CLIP_ACTIONS,
  PICKERS,
  REWORK,
  WORDS,
  actionLabel,
  refusalText,
  unavailableText,
} from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { remember, remembered, settingFields } from "../../core/controls.js";
import { canQueue } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { closeAfterRework, markRework } from "../../core/store.js";

// --- phone actions (RG-140) ---------------------------------------------------------------------------------------
// The two steps (prepare, then confirm) and the waiting for the PC are core/ask.js's.

// Asking for a fix says what is wrong with the image, so the matching reason tags are switched on (the triage does
// that, and resends a decision already made for it with them).
const FIX_TAGS = { fix_face: ["face"], fix_hands: ["hands"], fix_both: ["face", "hands"] };

function ask(item, action) {
  if (FIX_TAGS[action]) bus.emit("tags:wanted", item, FIX_TAGS[action]);
  if (slots.claim("action.open", { why: "ask", item, action })) return; // RG-160: the PC is away
  if (WORDS[action]) askWords(item, action);
  else openAction(item, action);
}

// REVIEW-LANES: a lane's Fix ▸ (and the item screen's suggested action) asks that action at once.
export function suggest({ item, action, open = false }) {
  if (open && action) ask(item, action);
}

// Owner, 2026-11-29: on the review screen each action is in its workflow's sheet (the "place" the triage asks for):
// Rework holds the fixes and prompt changes, Make clip holds Make video, and a clip's Continue holds Continue clip.
// Without a place (a compare) the row has them all, as before. PHONE-STORYBOARD: the Storyboard actions are on those
// sheets too, and in the item screen's More panel ("storyboard"), where they need no lane decision first.
const PLACED = {
  rework: ["fix_face", "fix_hands", "fix_both", "more_like_this", "another_model", "aspect_ratio", "prompt_tweak"],
  clip: ["make_video", "storyboard_from_image"],
  continue: ["continue_clip", "storyboard_from_clip", "branch_take"],
  storyboard: ["storyboard_from_image", "storyboard_from_clip", "branch_take"],
};

export function actionRow(item, place) {
  const all = item.kind === "image" ? ACTIONS : item.kind === "video" ? CLIP_ACTIONS : [];
  const offered = place ? all.filter(([action]) => (PLACED[place] || []).includes(action)) : all;
  if (!offered.length || !canQueue()) return null;
  // What the PC says this picture's model cannot do is shown disabled, with one line saying why.
  const refused = new Set(item.unavailable?.actions || []);
  const row = el(
    "div",
    { class: "fixes", role: "group", "aria-label": "Ask the PC" },
    offered.map(([action, text]) => {
      const suggested = item.laneState && item.action === action && !refused.has(action);
      const node = el("button", { type: "button", text, onclick: () => ask(item, action), ...(suggested ? { class: "primary" } : {}) });
      node.disabled = refused.has(action);
      return node;
    }),
  );
  if (!offered.some(([action]) => refused.has(action))) return row;
  return el("div", {}, [row, el("p", { class: "muted unavailable-why", text: unavailableText(item.unavailable) })]);
}

function askWords(item, action) {
  const { required, hint, placeholder } = WORDS[action];
  const label = actionLabel(action);
  const input = el("input", { maxlength: "200", placeholder, "aria-label": label, autocomplete: "off" });
  const error = el("p", { class: "error", role: "alert" });
  // PHONE-BATCH-MOTION: what others offer under the box (Branch take's Motion ideas) fills it; nothing is asked.
  const tools = slots.render("words.tools", { item, target: action, max: 200 });
  const applied = (wanted) => {
    if (!input.isConnected) return bus.off("form:apply", applied);
    if (wanted.target === action && typeof wanted.values?.motion === "string") input.value = wanted.values.motion;
  };
  if (tools.length) bus.on("form:apply", applied);
  const go = () => {
    // One line of plain text: the PC refuses control characters, so they never leave the phone.
    const text = input.value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, 200);
    if (required && !text) {
      error.textContent = "Type a few words first.";
      return;
    }
    openAction(item, action, text ? { text } : {});
  };
  input.addEventListener("keydown", (event) => event.key === "Enter" && go());
  sheet(
    el("h2", { text: label }),
    el("p", { class: "muted", text: hint }),
    input,
    ...tools,
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Close", onclick: closeSheet }),
      el("button", { type: "button", class: "primary", text: "Ask the PC", onclick: go, hook: "actions.ask" }),
    ]),
  );
  input.focus();
}

function showChoices(item, action, choices) {
  const buttons = choices.items.map((choice) =>
    el("button", {
      type: "button",
      text: choice.current ? `${choice.label} (this picture)` : choice.label,
      "aria-pressed": String(choice.id === choices.selected),
      onclick: () => openAction(item, action, { choice: choice.id }),
    }),
  );
  return sheet(
    el("h2", { text: actionLabel(action) }),
    el("p", { class: "muted", text: PICKERS[action] }),
    el("div", { class: "choices", role: "group", "aria-label": "Options" }, buttons),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Close", onclick: closeSheet })]),
  );
}

// A rework is asked with the settings the owner last used, unless this ask names its own (or none: {}).
const withSettings = (action, extra) =>
  REWORK.has(action) ? { ...extra, settings: extra.settings || remembered(action) } : extra;

const hasSettings = (extra) => Object.keys(extra.settings || {}).length > 0;

// The PC refused a setting (or is too old to take any): the way out is to ask again without them.
const settingsRefused = (answer, extra) =>
  hasSettings(extra) &&
  (answer.reason_code === "invalid_record" ||
    ["setting_unknown", "setting_invalid"].includes(answer.receipt && answer.receipt.detail));

function offerReset(item, action, extra, answer) {
  return sheet(
    el("h2", { text: actionLabel(action) }),
    el("p", { class: "error", text: `Not possible: ${refusalText(answer)}` }),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Close", onclick: closeSheet }),
      el("button", {
        type: "button",
        class: "primary",
        text: "Reset to defaults and ask again",
        onclick: () => {
          remember(action, {});
          openAction(item, action, { ...extra, settings: {} });
        },
      }),
    ]),
  );
}

async function openAction(item, action, asked = {}) {
  const extra = withSettings(action, asked);
  if (slots.claim("action.open", { why: "ask", item, action, extra })) return;
  const label = actionLabel(action);
  const asking = PICKERS[action] && !extra.choice ? "Asking the PC for its options…" : "Asking the PC for a summary…";
  const node = sheet(el("h2", { text: label }), el("p", { class: "muted", text: asking }));
  const alive = () => document.getElementById("sheet") === node;
  const cancel = () =>
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", class: "primary", text: "Close", onclick: closeSheet }),
    ]);
  const fail = (text) => alive() && sheet(el("h2", { text: label }), el("p", { class: "error", text }), cancel());
  const params = { step: "prepare", ...extra };
  if (!hasSettings(extra)) delete params.settings;
  if (action === "more_like_this") params.count = 4;
  const body = {
    library_id: item.library_id,
    sha256: item.sha256,
    action,
    params,
    idempotency_key: idempotencyKey(),
  };
  try {
    const { record_id: recordId } = await sendRequest(body);
    if (alive()) bus.emit("action:asked", { node, item, action, recordId, step: "prepare" });
    const answer = await waitFor(recordId, alive);
    if (answer) showAnswer(item, action, recordId, answer, cancel, fail, extra);
  } catch (error) {
    if (!error.status && alive() && slots.claim("action.open", { why: "unreachable", item, action })) return;
    fail(error.status === 429 ? "Too many requests from this phone for now." : `Not sent: ${error.code || "no connection"}.`);
  }
}

function showAnswer(item, action, recordId, answer, cancel, fail, extra) {
  const label = actionLabel(action);
  if (answer.state === "pending") return fail("The PC has not answered yet. It may be off; ask again later.");
  const summary = answer.receipt && answer.receipt.action_summary;
  const choices = answer.receipt && answer.receipt.choices;
  if (answer.state === "applied" && choices && !summary) return showChoices(item, action, choices);
  if (answer.state === "refused" && REWORK.has(action)) markRework(item, false);
  if (answer.state === "refused" && slots.claim("action.open", { why: "not-ready", item, action, answer })) return;
  if (answer.state === "refused" && !(answer.reason_code === "summary_changed" && summary)) {
    if (settingsRefused(answer, extra)) return offerReset(item, action, extra, answer);
    return fail(`Not possible: ${refusalText(answer)}`);
  }
  if (answer.step === "confirm" && answer.state === "applied") {
    // PHONE-STORYBOARD: a new Storyboard is saved on the PC and queues nothing.
    const saved = answer.receipt.result?.[action]?.title;
    if (saved) {
      return sheet(
        el("h2", { text: `${label}: saved` }),
        el("p", { text: `The Storyboard "${saved}" is on the PC. Nothing was queued.` }),
        el("p", { class: "muted", text: "Open it from the Storyboard tab on the PC." }),
        cancel(),
      );
    }
    const ids = answer.receipt.job_ids || [];
    const where = summary && summary.queue_position === "next" ? "It runs next." : "It joins the queue.";
    return sheet(
      el("h2", { text: `${label}: queued` }),
      el("p", { text: `${ids.length} job${ids.length === 1 ? "" : "s"} admitted on the PC. ${where}` }),
      el("p", {
        class: "muted",
        text: REWORK.has(action)
          ? "This picture counts as reviewed. When the result arrives, compare the two and keep one."
          : "The result appears in the inbox once it is published.",
      }),
      el("div", { class: "sheet-actions" }, [
        el("button", { type: "button", class: "primary", text: "Close", onclick: () => closeAfterRework(item) }),
      ]),
    );
  }
  // PHONE-REWORK-KNOBS: edited fields must be seen in a summary before they can be queued.
  let shownValues = "";
  const adjust = settingFields(answer.receipt && answer.receipt.settings, extra.settings, {
    changed: () => offerCheck(),
    reset: () => remember(action, {}),
    resolved: summary.settings_resolved,
    context: { item, action },
  });
  if (adjust) shownValues = JSON.stringify(adjust.read());
  const check = el("button", {
    type: "button",
    class: "primary",
    text: "Check the changes",
    hidden: "",
    onclick: () => {
      const settings = adjust.read();
      remember(action, settings);
      openAction(item, action, {
        ...extra,
        ...(choices ? { choice: choices.selected } : {}),
        settings,
        assist: adjust.assist() || undefined, // PHONE-CONTROL P7: filled from an AI suggestion (left out if not)
        recipe: adjust.recipe() || undefined, // PHONE-CONTROL P5: the recipe the form was filled from
      });
    },
  });
  // After a reset the fields can match what the PC would do without this summary's settings: ask again then too.
  const offerCheck = () => {
    const edited = JSON.stringify(adjust.read()) !== shownValues;
    check.hidden = !edited;
    queue.hidden = edited;
  };
  const queue = el("button", {
        type: "button",
        class: "primary",
        text: summary.queue_position === "none" ? "Create" : "Queue",
        onclick: async (event) => {
          event.currentTarget.disabled = true;
          const alive = () => document.getElementById("sheet") === node;
          // This sheet replaced the one the request started on, so a refusal is shown while this one is open.
          const failHere = (text) => alive() && sheet(el("h2", { text: label }), el("p", { class: "error", text }), cancel());
          try {
            const sent = await sendRequest({
              library_id: item.library_id,
              sha256: item.sha256,
              action,
              params: { step: "confirm", prepared_record: recordId, summary_revision: summary.revision },
              idempotency_key: idempotencyKey(),
            });
            if (REWORK.has(action)) markRework(item, true);
            node.querySelector(".sheet-actions").replaceChildren(
              el("p", { class: "muted", text: "Sent…" }),
              el("button", { type: "button", text: "Close", onclick: () => closeAfterRework(item) }),
            );
            bus.emit("action:asked", { node, item, action, recordId: sent.record_id, step: "confirm" });
            const result = await waitFor(sent.record_id, alive);
            if (result) showAnswer(item, action, sent.record_id, result, cancel, failHere, extra);
          } catch (error) {
            failHere(`Not sent: ${error.code || "no connection"}.`);
          }
        },
      });
  const node = sheet(
    answer.state === "refused" ? el("p", { class: "error", text: "The PC's summary changed. Check it again." }) : null,
    ...summaryView(summary),
    adjust && adjust.node,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Close", onclick: closeSheet }),
      choices ? el("button", { type: "button", text: "Change", onclick: () => showChoices(item, action, choices) }) : null,
      check,
      queue,
    ]),
  );
  return node;
}
