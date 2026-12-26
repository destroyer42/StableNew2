// AI help for one settings form (PHONE-CONTROL W8, design section 8). The phone sends an "assist" control: the form's
// target, what the owner changed in it and, for "What next?", their own words. The PC asks its AI and answers with
// suggestions written as that form's own keys and values, already checked like a request from this phone. "Apply"
// fills the form ("form:apply"); the owner then checks the summary and queues, as always. Nothing here queues, and an
// ask is never saved to wait for the PC: an answer is the point of it.

import { aiState, askAi, keptAge, keptAsk, resumeAi } from "../../core/aiask.js";
import { bus } from "../../core/bus.js";
import { el, toast } from "../../core/dom.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { checkName } from "../../core/flow.js";

const MAX_WORDS = 300;
const ASKS = {
  rework_advice: { button: "What next? ✦", title: "What next?" },
  prompt_rewrite: { button: "Suggest ✦", title: "Prompt suggestions" },
};
const SOURCES = { local: "the PC's AI", remote: "the PC's remote AI" };

const button = (text, onclick, primary = false) =>
  el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });

// The words a field holds may be long; only plain lines leave the phone (the PC refuses control characters).
const plain = (text) => text.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();

// What the form says differs from the PC's own, plus edited prompts the form does not draw (the prompt editor's).
function changedSettings(context) {
  const values = { ...(context.read ? context.read() : {}), ...(context.prompts ? context.prompts() : {}) };
  return Object.fromEntries(
    Object.entries(values).filter(([, value]) => ["string", "number", "boolean"].includes(typeof value)),
  );
}

function suggestionNode(target, answer, suggestion) {
  const apply = button("Apply", () => {
    bus.emit("form:apply", {
      target,
      values: suggestion.values,
      note: "from_ai",
      suggestion: answer.suggestion_id,
    });
    apply.disabled = true;
    apply.textContent = "Done";
    toast(`Filled in. Next: ${checkName(false)}.`);
  });
  return el("div", { class: "assist-suggestion" }, [
    el("p", { class: "assist-change", text: `✦ ${suggestion.label}${suggestion.note === "clamped" ? " (kept in range)" : ""}` }),
    el("p", { class: "muted", text: suggestion.why }),
    el("div", { class: "assist-apply" }, [apply]),
  ]);
}

function answerNodes(target, answer) {
  const by = SOURCES[answer.by] || "the PC's AI";
  return [
    answer.said ? el("p", { class: "muted", text: `You said: ${answer.said}` }) : null,
    ...answer.suggestions.map((suggestion) => suggestionNode(target, answer, suggestion)),
    ...(answer.used || []).map((text) => el("p", { class: "muted", text })),
    el("p", {
      class: "muted",
      text: `Suggestions from ${by}${answer.preview ? " (Preview)" : ""}. Nothing is queued until you do.`,
    }),
  ];
}

// One of this form's asks, as core/aiask.js takes it.
const askOf = (context, kind, panel, again, words = "") => ({
  item: context.item,
  form: context.for || context.target,
  kind,
  panel,
  params: () => {
    const settings = changedSettings(context);
    return { ...(words ? { text: words } : {}), ...(Object.keys(settings).length ? { settings } : {}) };
  },
  draw: (answer) => answerNodes(context.target, answer),
  again,
  idle: () => panel.replaceChildren(),
});

// "What next?": the owner's words first (optional), then the ask.
function wordsBox(context, panel, again) {
  const input = el("textarea", {
    rows: "2",
    maxlength: String(MAX_WORDS),
    placeholder: "What did you want? e.g. more contrast, keep the face",
    "aria-label": "What did you want?",
  });
  const draft = draftId(context.item, `assist-${context.target}`);
  const typed = keepText(draft, { words: input });
  const go = () => (dropDraft(draft), void askAi(askOf(context, "rework_advice", panel, again, plain(input.value).slice(0, MAX_WORDS))));
  panel.ask = null;
  panel.replaceChildren(
    ...(typed.line ? [typed.line] : []),
    el("label", { class: "assist-words" }, [el("span", { text: "What did you want? (optional)" }), input]),
    el("p", {
      class: "muted",
      text: "The AI reads this form's options, your words and any finding it saved that you can see. It may also read what you keep with this model. It does not see the picture.",
    }),
    el("div", { class: "assist-row" }, [button("Close", () => panel.replaceChildren()), button("Ask the AI", go, true)]),
  );
  input.focus();
}

// What this form's last ask came to: an answer not seen yet is drawn at once, a seen one waits behind one button.
function lastAnswer(panel, asks) {
  const found = asks.map((ask) => ({ ask, entry: keptAsk(ask) })).filter(({ entry }) => entry);
  const last = found.sort((one, two) => two.entry.at - one.entry.at)[0];
  if (!last) return;
  const open = () => resumeAi(last.ask, last.entry);
  if (!last.entry.result) return open();
  panel.replaceChildren(el("div", { class: "assist-row" }, [button(`Last answer (${keptAge(last.entry)}) ▸`, open)]));
}

// The buttons a form gets, and the panel the answer is drawn in. ``context`` is the form.tools context:
// {item, action, target, descriptors, read, for?, prompts?}.
export function assistTools(context) {
  if (!context.item || !context.target || !context.item.library_id) return null;
  const panel = el("div", { class: "assist-panel", "aria-live": "polite" });
  const advice = () => wordsBox(context, panel, advice);
  const rewrite = () => void askAi(askOf(context, "prompt_rewrite", panel, rewrite));
  const asks = [askOf(context, "rework_advice", panel, advice)];
  const buttons = [button(ASKS.rework_advice.button, advice)];
  if (context.prompts) {
    asks.push(askOf(context, "prompt_rewrite", panel, rewrite));
    buttons.unshift(button(ASKS.prompt_rewrite.button, rewrite));
  }
  lastAnswer(panel, asks);
  return el("div", { class: "assist" }, [el("div", { class: "assist-row" }, [...buttons, aiState()]), panel]);
}
