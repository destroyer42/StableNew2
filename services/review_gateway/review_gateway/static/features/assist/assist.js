// AI help for one settings form (PHONE-CONTROL W8, design section 8). The phone sends an "assist" control: the form's
// target, what the owner changed in it and, for "What next?", their own words. The PC asks its AI and answers with
// suggestions written as that form's own keys and values, already checked like a request from this phone. "Apply"
// fills the form ("form:apply"); the owner then checks the summary and queues, as always. Nothing here queues, and an
// ask is never saved to wait for the PC: an answer is the point of it.

import { api, idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { bus } from "../../core/bus.js";
import { refusalText } from "../../core/catalog.js";
import { el, toast } from "../../core/dom.js";
import { STATUS_STALE_MS } from "../../core/status.js";

const MAX_WORDS = 300;
const ASKS = {
  rework_advice: { button: "What next? ✦", title: "What next?" },
  prompt_rewrite: { button: "Suggest ✦", title: "Prompt suggestions" },
};
// Why the PC's AI could not answer (result.assist.unavailable).
const UNAVAILABLE = {
  not_set_up: "The AI on the PC is not set up or not turned on, so it could not be asked.",
  cannot_load: "The AI on the PC could not load: there is not enough free memory on the PC right now. Ask again later.",
  generating:
    "The PC is making pictures or clips, and its AI only runs while nothing is generating (unless it uses the remote GPU). Ask again when the queue is idle.",
  busy: "The AI on the PC is answering another request. Ask again in a minute.",
  timed_out: "The AI on the PC took too long and was stopped. Ask again later.",
  no_answer: "The AI on the PC gave no answer it could use. Ask again, perhaps in other words.",
  refused: "The AI on the PC would not answer this.",
  nothing_usable: "The AI's ideas did not fit this form's settings. Ask again in other words, or change a setting yourself.",
};
const SOURCES = { local: "the PC's AI", remote: "the PC's remote AI" };

const button = (text, onclick, primary = false) =>
  el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });

// As the prompt editor and the Queue tab tell it: the PC has been seen in the last minutes.
async function pcAway() {
  try {
    const { pc_seen_at: seen, now } = await api("/api/requests");
    return !seen || Date.parse(now) - Date.parse(seen) > STATUS_STALE_MS;
  } catch (error) {
    return !error.status;
  }
}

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
    apply.textContent = "Applied";
    toast("Filled in. Check the changes, then queue.");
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
    el("p", {
      class: "muted",
      text: `Suggestions from ${by}${answer.preview ? " (Preview)" : ""}. Nothing is queued until you do.`,
    }),
  ];
}

function refusedText(answer) {
  const reason = answer.receipt?.result?.assist?.unavailable;
  if (UNAVAILABLE[reason]) return UNAVAILABLE[reason];
  if (answer.receipt?.detail === "control_unavailable") return "StableNew on the PC does not offer this yet.";
  return `Not possible: ${refusalText({ ...answer, control: "assist" })}`;
}

// One ask, drawn into ``panel``. ``asking`` is the panel's current ask; a later one makes this one stop looking.
async function ask(context, kind, words, panel, again) {
  const target = context.target;
  const token = {};
  panel.ask = token;
  const alive = () => panel.isConnected && panel.ask === token;
  const show = (...nodes) => alive() && panel.replaceChildren(...nodes.filter(Boolean));
  const done = (text) => show(el("p", { class: "muted", text }), el("div", { class: "assist-row" }, [button("Ask again", again)]));
  show(el("p", { class: "muted", text: "Checking that the PC is there…" }));
  if (await pcAway()) return done("The PC is away. AI help needs the PC to be there; ask again when it is back.");
  const settings = changedSettings(context);
  const params = {
    step: "prepare",
    ask: kind,
    for: context.for || target,
    ...(words ? { text: words } : {}),
    ...(Object.keys(settings).length ? { settings } : {}),
  };
  let recordId = "";
  const stop = button("Stop waiting", async () => {
    panel.ask = null;
    panel.replaceChildren();
    if (recordId) await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null);
  });
  show(el("p", { class: "muted", text: "Asking the AI on the PC… This can take a minute." }), el("div", { class: "assist-row" }, [stop]));
  try {
    ({ record_id: recordId } = await sendRequest({
      control: "assist",
      target: { item: { library_id: context.item.library_id, sha256: context.item.sha256 } },
      params,
      idempotency_key: idempotencyKey(),
    }));
    const answer = await waitFor(recordId, alive);
    if (!answer) return;
    if (answer.state === "pending") return done("The PC has not answered. It may be off or busy; ask again later.");
    const result = answer.receipt?.result?.assist;
    if (answer.state === "applied" && result?.suggestions?.length) {
      return show(...answerNodes(target, result), el("div", { class: "assist-row" }, [button("Ask again", again)]));
    }
    done(answer.state === "applied" ? UNAVAILABLE.nothing_usable : refusedText(answer));
  } catch (error) {
    if (error.status === 429) return done("Too many requests from this phone for now.");
    done(error.status ? `Not sent: ${error.code}.` : "Not sent: no connection. AI help needs the PC to be there.");
  }
}

// "What next?": the owner's words first (optional), then the ask.
function wordsBox(context, panel, again) {
  const input = el("textarea", {
    rows: "2",
    maxlength: String(MAX_WORDS),
    placeholder: "What did you want? e.g. more contrast, keep the face",
    "aria-label": "What did you want?",
  });
  const go = () => ask(context, "rework_advice", plain(input.value).slice(0, MAX_WORDS), panel, again);
  panel.ask = null;
  panel.replaceChildren(
    el("label", { class: "assist-words" }, [el("span", { text: "What did you want? (optional)" }), input]),
    el("p", { class: "muted", text: "The AI reads this form's settings and your words, not the picture." }),
    el("div", { class: "assist-row" }, [button("Cancel", () => panel.replaceChildren()), button("Ask the AI", go, true)]),
  );
  input.focus();
}

// The buttons a form gets, and the panel the answer is drawn in. ``context`` is the form.tools context:
// {item, action, target, descriptors, read, for?, prompts?}.
export function assistTools(context) {
  if (!context.item || !context.target || !context.item.library_id) return null;
  const panel = el("div", { class: "assist-panel", "aria-live": "polite" });
  const advice = () => wordsBox(context, panel, advice);
  const rewrite = () => ask(context, "prompt_rewrite", "", panel, rewrite);
  const buttons = [button(ASKS.rework_advice.button, advice)];
  if (context.prompts) buttons.unshift(button(ASKS.prompt_rewrite.button, rewrite));
  return el("div", { class: "assist" }, [el("div", { class: "assist-row" }, buttons), panel]);
}
