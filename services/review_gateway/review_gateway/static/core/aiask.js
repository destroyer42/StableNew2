// Asking the PC's AI from a form (PHONE-CONTROL P7, MOTION-PROMPTS, PHONE-AI-ASKS): whether it would answer now, one
// ask and its answer, and the answer kept on this phone, so that closing the form loses nothing. The answer fills a
// form and queues nothing. An ask is never saved to wait for the PC: an answer is the point of it.
// Where the PC says a refused ask may be retried (PHONE-AI-RETRY), one press sends it to the uncensored model.

import { api, idempotencyKey } from "./api.js";
import { pcAway, sendRequest, waitFor } from "./ask.js";
import { bus } from "./bus.js";
import { refreshSection, refusalText, section } from "./catalog.js";
import { el } from "./dom.js";
import { readSetting, writeSetting } from "./settings.js";
import { ago } from "./text.js";

// The PC's "assist" section, beside the buttons that ask. An older PC or gateway has none, and then nothing is said.
const STATES = {
  ready: "AI ready",
  working: "AI busy: ask in a minute",
  checking: "Checking the AI…",
  generating: "The AI runs when the queue is idle",
  pc_only: "AI worker away: the PC's own AI answers",
  away: "AI worker away",
  off: "AI not set up",
};
const STATE_MS = 15000; // how often the PC may publish it

// Why the PC's AI could not answer (result.assist.unavailable). A form may say some of these its own way.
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
  worker_away: "The AI worker did not answer: it may be off, asleep or restarting. Ask again when it is back.",
  retry_gone:
    "The PC can no longer retry that ask: it is too old, something changed, or the uncensored model is not approved. Nothing was sent. Ask again.",
};

// The same words for a page that says why something was not suggested.
export const whyNot = (reason) => (Object.hasOwn(UNAVAILABLE, reason) ? UNAVAILABLE[reason] : "");

// Asks of the last day, newest first: {key, id, at, words?, retry?, result?}. ``result`` is there once the answer has
// been shown; ``retry`` marks an ask of the uncensored model. The name makes the end of the pairing wipe them with the PC's sections (core/api.js).
const KEPT = "rg.section.ai-answers";
const KEEP_MS = 24 * 60 * 60 * 1000;
const KEEP_MAX = 20;

const ASKING = "Asking the AI on the PC… This can take a minute. You can close this: the answer is kept.";
const ASKING_RETRY = "Asking the uncensored model on the PC… This can take a minute. You can close this: the answer is kept.";
const asking = (retry) => (retry ? ASKING_RETRY : ASKING);
// The start of the PC's lines that say what went into the question: a saved finding, or what you keep.
const USED = "Used what ";

const button = (text, onclick) => el("button", { type: "button", text, onclick });
const muted = (text) => el("p", { class: "muted", text });
const row = (...buttons) => el("div", { class: "assist-row" }, buttons);
const age = (at) => ago(new Date(at).toISOString(), new Date().toISOString());

function kept() {
  const found = readSetting(KEPT, []);
  return Array.isArray(found) ? found.filter((entry) => Date.now() - entry?.at < KEEP_MS) : [];
}
// ``about`` names what an ask is about when it is not a picture (``target`` is then sent instead of ``item``).
const keyOf = ({ item, about, form, kind }) => [kind, form, ...(about || [item.library_id, item.sha256])].join("/");
const keep = (entry) => writeSetting(KEPT, [entry, ...kept().filter(({ key }) => key !== entry.key)].slice(0, KEEP_MAX));
const forget = (id) => {
  if (kept().some((entry) => entry.id === id)) writeSetting(KEPT, kept().filter((entry) => entry.id !== id));
};

const cancel = (id) => api(`/api/actions/${id}/cancel`, {}).catch(() => null);

// The line beside the buttons. ``picture``: only the worker's model reads pictures, so the PC's own AI does not help.
export function aiState({ picture = false } = {}) {
  const node = el("span", { class: "muted ai-state" });
  let away = null; // not known yet
  let checking = false;
  const draw = () => {
    const state = section("assist")?.body?.state;
    if (!state || away === null) return;
    node.textContent = away ? "PC away" : STATES[picture && state === "pc_only" ? "away" : state] || "";
  };
  const check = async () => {
    if (checking) return;
    checking = true;
    await refreshSection("assist", STATE_MS);
    if (section("assist")) away = await pcAway();
    checking = false;
    draw();
  };
  const here = () => {
    if (node.isConnected) return true;
    bus.off("catalog:changed", changed);
    bus.off("app:refresh", again);
    return false;
  };
  const changed = (name) => here() && name === "assist" && (away === null ? void check() : draw());
  const again = () => here() && void check();
  bus.on("catalog:changed", changed);
  bus.on("app:refresh", again);
  void check();
  return node;
}

// What a panel shows for one ask. A later ask in the same panel, or ``panel.ask = null``, makes this one stop.
function watch({ panel, again, idle }) {
  const token = {};
  panel.ask = token;
  const current = () => panel.ask === token;
  const show = (...nodes) => current() && panel.replaceChildren(...nodes.filter(Boolean));
  return {
    current,
    alive: () => current() && panel.isConnected,
    show,
    done: (text, other = null) => {
      const buttons = row(button("Ask again", again), ...(other ? [other] : []));
      if (other) buttons.classList.add("assist-choice"); // two buttons of words still make one row on a phone
      show(muted(text), buttons);
    },
    waiting: (text, id = "") =>
      show(
        muted(text),
        row(
          button("Stop waiting", async () => {
            panel.ask = null;
            idle();
            if (!id) return; // still on its way: askAi() takes it back once it has been sent
            forget(id);
            await cancel(id);
          }),
        ),
      ),
  };
}

function drawAnswer(ask, look, entry) {
  const clear = () => {
    forget(entry.id);
    ask.panel.ask = null;
    ask.idle();
  };
  const from = entry.retry ? muted("From the uncensored model.") : null;
  look.show(from, ...ask.draw(entry.result), row(button("Ask again", ask.again), button("Clear", clear)));
}

function refusedText(answer, words) {
  const reason = answer.receipt?.result?.assist?.unavailable || answer.receipt?.detail;
  if (Object.hasOwn(words, reason)) return words[reason];
  if (answer.receipt?.detail === "control_unavailable") return "StableNew on the PC does not offer this yet.";
  return `Not possible: ${refusalText({ ...answer, control: "assist" })}`;
}

// Waits for the answer and draws it. A form that is closed meanwhile finds it again: only an answer that was shown is
// kept with its words, and only a refusal that was shown is forgotten.
async function follow(ask, look, entry) {
  const words = { ...UNAVAILABLE, ...ask.words };
  if (entry.retry) words.refused = "The uncensored model would not answer this either.";
  try {
    const answer = await waitFor(entry.id, look.alive);
    if (!answer || !look.alive()) return;
    if (answer.state === "pending") return look.done("The PC has not answered. It may be off or busy; ask again later.");
    const result = answer.receipt?.result?.assist;
    if (answer.state === "applied" && ((result?.suggestions || result?.variations)?.length || result?.action)) {
      const used = (answer.receipt.action_summary?.lines || []).filter((line) => line.startsWith(USED));
      const answered = { ...entry, result: used.length ? { ...result, used } : result };
      keep(answered);
      return drawAnswer(ask, look, answered);
    }
    forget(entry.id);
    if (answer.state === "applied") return look.done(words.nothing_usable);
    // Only the PC offers the retry, and never for an ask that was one. It is never sent without this press.
    const again = () => void askAi({ ...ask, retry: { words: entry.words } });
    const offered = result?.retry === "uncensored" && !entry.retry;
    look.done(refusedText(answer, words), offered ? button("Try with the uncensored model", again) : null);
  } catch (error) {
    forget(entry.id);
    look.done(error.status === 404 ? "The answer is no longer there. Ask again." : `Not read: ${error.code || "no answer"}.`);
  }
}

// Sends one ask; the record's id, or "" once the panel says why not.
async function send(ask, look, params) {
  look.show(muted("Checking that the PC is there…"));
  if (await pcAway()) {
    look.done("The PC is away. AI help needs the PC to be there; ask again when it is back.");
    return "";
  }
  look.waiting(asking(ask.retry));
  try {
    const { record_id: id } = await sendRequest(requestOf(ask, params));
    return id;
  } catch (error) {
    look.done(notSent(error));
    return "";
  }
}

// What the form says now. A retry takes the refused ask's words, not whatever a field says by then.
function paramsOf({ params, retry }) {
  if (!retry) return params();
  const { text: _now, ...form } = params();
  return { ...form, ...(retry.words ? { text: retry.words } : {}), retry: "uncensored" };
}

const requestOf = (ask, params = paramsOf(ask)) => ({
  control: "assist",
  target: ask.target || { item: { library_id: ask.item.library_id, sha256: ask.item.sha256 } },
  params: { step: "prepare", ask: ask.kind, for: ask.form, ...params },
  idempotency_key: idempotencyKey(),
});

function notSent(error) {
  if (error.status === 429) return "Too many requests from this phone for now.";
  return error.status ? `Not sent: ${error.code}.` : "Not sent: no connection. AI help needs the PC to be there.";
}

// Reasons that are not about the picture asked about: asking about the next one would end the same way.
const NOT_THE_PICTURE = new Set(["not_set_up", "cannot_load", "generating", "worker_away", "control_unavailable"]);

// One ask with no panel of its own, for a list that asks picture by picture (PHONE-BATCH-MOTION): {result}, or
// {why, stop} where ``stop`` says the next ask would end the same way; null once ``alive`` says nobody is waiting.
// ``sent(id)`` names the request, so that a Stop can cancel it (``stopAsk``). Nothing is kept here.
export async function askOnce(ask, alive, sent = () => {}) {
  const words = { ...UNAVAILABLE, ...ask.words };
  if (await pcAway()) return { why: "The PC is away. AI help needs the PC to be there.", stop: true };
  if (!alive()) return null;
  try {
    const { record_id: id } = await sendRequest(requestOf(ask));
    sent(id);
    const answer = await waitFor(id, alive);
    if (!answer) return null;
    if (answer.state === "pending") return { why: "The PC has not answered. It may be off or busy.", stop: true };
    const result = answer.receipt?.result?.assist;
    if (answer.state === "applied" && result?.suggestions?.length) return { result };
    const reason = result?.unavailable || answer.receipt?.detail;
    const why = answer.state === "applied" ? words.nothing_usable : refusedText(answer, words);
    return { why, stop: NOT_THE_PICTURE.has(reason) };
  } catch (error) {
    if (error.status === 404) return { why: "The answer is no longer there." };
    return { why: notSent(error), stop: true };
  }
}

export const stopAsk = (id) => void cancel(id);

// One ask, drawn into ``panel``: {item (or target and about), form, kind, panel, params(), draw(result), again(), idle(),
// words?, retry?}. ``idle`` draws the panel with no ask in it; ``words`` are the form's own reasons.
export async function askAi(ask) {
  const look = watch(ask);
  ask.panel.sending = true; // until it is sent, coming back to the panel does not bring the ask before it back
  const params = paramsOf(ask);
  const id = await send(ask, look, params).finally(() => (ask.panel.sending = false));
  if (!id) return;
  if (!look.current()) return void cancel(id); // stopped while it was sent
  const entry = { key: keyOf(ask), id, at: Date.now(), words: params.text, retry: ask.retry ? true : undefined };
  keep(entry);
  look.waiting(asking(entry.retry), id);
  return follow(ask, look, entry);
}

// This form's last ask about this picture, or null. With a ``result`` its answer has been shown before.
export const keptAsk = (ask) => kept().find(({ key }) => key === keyOf(ask)) || null;
export const keptAge = (entry) => age(entry.at);

// Draws a kept ask again: the answer, or the wait for it.
export function resumeAi(ask, entry) {
  if (ask.panel.sending) return;
  const look = watch(ask);
  if (entry.result) return drawAnswer(ask, look, entry);
  const whose = entry.retry ? "the uncensored model's" : "the AI's";
  look.waiting(`Waiting for ${whose} answer (asked ${age(entry.at)})…`, entry.id);
  setTimeout(() => void follow(ask, look, entry), 0); // the form is put on the page first
}
