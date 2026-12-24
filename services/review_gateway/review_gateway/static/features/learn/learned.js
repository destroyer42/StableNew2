// LEARN-LOOP LOOP-3: "Learned" - what Learning suggests from your decisions, and what changed. A list of its own, never
// over a picture. Everything shown is the PC's "learned" section, as text; every act is asked of the PC, which checks
// that the card still stands. Accept, Never and Undo show the PC's summary and are confirmed; Not now and Noted are one
// tap. "Test it" is the Learning test builder on a picture of the card's model (P6), with its own summary and Queue.

import { api, idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { refreshSection, refusalText, section } from "../../core/catalog.js";
import { closeSheet, el, sheet, show, toast } from "../../core/dom.js";
import { checkWithPc, laterButton, notSent, queueForLater } from "../../core/flow.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { route } from "../../core/router.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { slots } from "../../core/slots.js";
import { loadRun } from "../../core/store.js";
import { openTest, pictureGrid, testSources } from "./builder.js";
import { closedView, openView } from "./open.js";

const TITLE = "Learned";
const SHOWN = 3; // the rest are behind "More"
const PICTURES = 24;
const GROUPS = 30; // the newest groups looked through, where the gateway cannot look pictures up by model
// The PC publishes what changed on its next sync cycle, so look again until the section moves.
const FOLLOW_MS = 2500;
const FOLLOW_TRIES = 16;
const CLASSES = {
  controlled: "from controlled ratings",
  observational: "observed, not a test",
  envelope: "model comparison",
  video: "video",
};

// LEARNED-4: what Not now and Never do, and where the hidden cards come back.
const ASIDE = "Not now hides this card until its evidence changes. Never hides it for this model and factor. Restore brings both back.";
const ASIDE_NO_NEVER = "Not now hides this card until its evidence changes. Restore brings it back. There is no Never for this card.";
const note = (text) => el("p", { class: "muted", text });
const button = (text, onclick, primary) => el("button", { type: "button", class: primary ? "primary" : "", text, onclick });
const learned = () => section("learned")?.body || null;
let showAll = false;

export const hasLearned = () => Boolean(learned()?.cards.length || learned()?.changes.length || learned()?.closed?.length);

export function learnedRow() {
  if (!canQueue() || !hasLearned()) return null;
  const waiting = learned().cards.length + learned().more;
  const label = waiting ? `Learned · ${waiting} to look at` : "Learned · what changed";
  return el("button", { type: "button", class: "wide learned-row", text: label, onclick: () => (location.hash = "#/learned") });
}

async function follow(name, before) {
  for (let tried = 0; tried < FOLLOW_TRIES && section(name)?.revision === before; tried += 1) {
    await new Promise((resolve) => setTimeout(resolve, FOLLOW_MS));
    await refreshSection(name, 0); // a change is "catalog:changed", which draws the screen again
  }
}

// --- asking the PC ------------------------------------------------------------------------------------------------

const messageOf = (answer) => answer.receipt?.result?.learned?.message || "Done on the PC.";

// ``request``: {target, params}. ``oneTap`` sends the act at once; otherwise it goes through the one request flow
// (core/flow.js) and the PC's summary comes first, under a button that says what it does.
// ``canWait`` offers "Queue for later" when the PC cannot be reached (never for a close: the PC shows its summary first).
// ``watched`` is the section the asking screen is drawn from (Learning tests asks too, LEARN-PHONE-RATE).
export async function act(title, { target, params }, oneTap, canWait = true, watched = "learned") {
  const before = section(watched)?.revision;
  const request = { control: "learned", target };
  const send = (body) => sendRequest({ ...request, params: body, idempotency_key: idempotencyKey() });
  const later = canWait ? () => queueForLater(request, params) : null;
  const say = (text, ...actions) =>
    sheet(
      el("h2", { text: title }),
      el("p", { class: "muted", text }),
      el("div", { class: "sheet-actions" }, [...actions, button("Close", closeSheet)]),
    );
  const refused = (answer) => {
    say(`Not done. ${refusalText(answer)}`);
    void refreshSection(watched, 0);
  };
  if (!oneTap) {
    const done = (_, receipt) => {
      void follow(watched, before);
      return { title: `${title}: done`, text: messageOf({ receipt }) };
    };
    return checkWithPc({ title, params, send, later, refused, done, outcome: () => title });
  }
  const node = say(t("flow.sending"));
  const alive = () => document.getElementById("sheet") === node;
  const away = (text) => say(t(later ? text : "flow.gone"), later && laterButton(later));
  try {
    const { record_id: recordId } = await send({ step: "queue", ...params });
    const answer = await waitFor(recordId, alive);
    if (!answer) return;
    if (answer.state === "pending") return away("flow.silent");
    if (answer.state !== "applied") return refused(answer);
    closeSheet();
    toast(messageOf(answer));
    void follow(watched, before);
  } catch (error) {
    if (!alive()) return;
    if (!error.status) return away("flow.unreachable");
    say(notSent(error));
  }
}

// --- pictures to test with ----------------------------------------------------------------------------------------

// LEARNED-FIX-1: the gateway looks pictures up by model, however old they are. ``null``: it could not say (an older
// gateway, or no answer), and the phone does what it did before.
async function lookedUp(path, name) {
  try {
    const found = (await api(path))[name];
    return Array.isArray(found) ? found : null;
  } catch {
    return null;
  }
}

export const storedPictures = (query) => lookedUp(`/api/test-pictures?${new URLSearchParams(query)}`, "items");

// The keys of the models the phone holds a picture of, asked once for all cards.
export async function testedModels() {
  const found = await lookedUp("/api/test-pictures/models", "models");
  return found && new Set(found);
}

// LEARNED-2: when the PC listed the pictures it has proven it can start from (``test.starts``), that list decides and
// the phone's own pictures do not; with none listed the card says so. Without the list, the phone's models decide.
export const startsOf = (card) => (Array.isArray(card.test?.starts) ? card.test.starts : null);
export const testOffered = (card, models) => {
  const starts = startsOf(card);
  if (starts) return starts.length > 0;
  return !models || !card.test || models.has(card.test.model_key);
};
export const noStartText = (card) =>
  startsOf(card)
    ? `The PC has no finished picture made with ${card.test.model} that it can start a test from (its file may be gone, moved or not in this phone's library). Make a few with it, then come back.`
    : `This phone has no picture made with ${card.test.model}, so it cannot be tested here.`;

let withPictures = null;

// --- the screen ---------------------------------------------------------------------------------------------------

function cardActs(card, models) {
  const target = { proposal: card.id };
  const about = (name) => ({ act: name, revision: card.revision });
  const isDefault = card.kind === "make_default";
  const found = [];
  if (card.acts.includes("accept")) {
    // LEARNED-3: a note changes nothing, so its button says only that you read it.
    const label = isDefault ? "Accept" : "Got it";
    found.push(button(label, () => act(isDefault ? "Make it the default" : "Got it", { target, params: about("accept") }, !isDefault), true));
  }
  if (card.acts.includes("test") && testOffered(card, models)) {
    found.push(button("Test it", () => (location.hash = `#/learned/test/${card.id}`), true));
  }
  if (card.acts.includes("not_now")) found.push(button("Not now", () => act("Not now", { target, params: about("not_now") }, true)));
  if (card.acts.includes("never")) found.push(button("Never", () => act("Never suggest this", { target, params: about("never") }, false)));
  const aside = card.acts.includes("never") ? ASIDE : ASIDE_NO_NEVER;
  return el("div", {}, [el("div", { class: "learned-acts" }, found), card.acts.includes("not_now") ? note(aside) : null]);
}

export function cardView(card, scope, models = withPictures) {
  return el("article", { class: "learn-card learned-card", "data-card": card.id }, [
    el("h3", { text: card.title }),
    el("p", { text: card.will }),
    el("p", { class: "learned-evidence", text: `Evidence: ${card.evidence} · ${CLASSES[card.evidence_class] || card.evidence_class}` }),
    ...card.why.map((reason) => el("p", { class: "muted", text: `Why: ${reason}` })),
    card.tested ? el("p", { class: "learned-tested", text: `Test queued ${card.tested}. Rate it under More, To rate.` }) : null,
    el("details", {}, [
      el("summary", { text: "How sure is this?" }),
      el("p", { class: "muted", text: card.limitation }),
      card.kind === "make_default" ? el("p", { class: "muted", text: scope }) : null,
    ]),
    card.open ? openView(card, act) : null,
    card.acts.includes("test") && !testOffered(card, models)
      ? el("p", { class: "muted", text: noStartText(card) })
      : null,
    cardActs(card, models),
    ...(card.test ? slots.render("model.links", { key: card.test.model_key, hook: "learned.model" }) : []),
  ]);
}

function changeView(change, scope) {
  const undo = () =>
    act("Undo the change", { target: { proposal: change.proposal }, params: { act: "undo", decision: change.id } }, false);
  return el("article", { class: "learn-card learned-change" }, [
    el("p", { text: change.headline }),
    change.keep ? el("p", { class: "learned-keep", text: change.keep }) : null,
    change.because
      ? el("details", {}, [el("summary", { text: "Why" }), el("p", { class: "muted", text: change.because }), el("p", { class: "muted", text: scope })])
      : null,
    change.undo ? el("div", { class: "learned-acts" }, [button("Undo", undo)]) : null,
  ]);
}

const restore = () => act("Show the hidden cards", { target: { proposal: "all" }, params: { act: "restore" } }, false);

function draw() {
  const body = learned();
  if (!body) return show(TITLE, true, note("The PC has not offered anything here yet."));
  const shown = showAll ? body.cards : body.cards.slice(0, SHOWN);
  const rest = body.cards.length - shown.length;
  const toggle = () => {
    showAll = !showAll;
    draw();
  };
  show(
    TITLE,
    true,
    ...body.problems.map((problem) => el("p", { class: "error", text: problem })),
    el("h2", { text: "Suggestions" }),
    ...(shown.length ? shown.map((card) => cardView(card, body.scope)) : [note("No suggestions right now.")]),
    rest > 0 ? button(`More (${rest})`, toggle) : showAll && body.cards.length > SHOWN ? button("Fewer", toggle) : null,
    body.more ? note(`${body.more} more are on the PC.`) : null,
    body.hidden ? note(`${body.hidden} you put aside are hidden.`) : null,
    body.hidden ? button("Restore hidden cards", restore) : null,
    el("h2", { text: "What changed" }),
    ...(body.changes.length ? body.changes.map((change) => changeView(change, body.scope)) : [note("No recipe has been changed yet.")]),
    ...(body.closed?.length ? [el("h2", { text: "Closed from the phone" }), ...closedView(body.closed, act)] : []),
  );
}

// Review home and More draw their Learned row once, without waiting for the section (so they stay quick). When the
// section arrives or changes while one of them is showing, it is drawn again so the row appears.
export const redrawLearned = () => {
  if (location.hash === "#/learned") draw();
  else if (["", "#", "#/", "#/more"].includes(location.hash)) route();
};

async function ready(view, title) {
  show(title, true, note("Asking the PC…"));
  await loadScopes();
  if (!canQueue()) {
    view.alive() && show(title, true, note("This phone may not change things on the PC."));
    return false;
  }
  await refreshSection("learned", 0);
  return view.alive();
}

export async function showLearned(view) {
  if (!(await ready(view, TITLE))) return;
  withPictures = await testedModels();
  if (view.alive()) draw();
}

// --- Test it ------------------------------------------------------------------------------------------------------

// A checkpoint as the PC compares it: before any "[hash]", its last part, without the weights extension.
const modelKey = (name) =>
  String(name || "")
    .split(" [")[0]
    .trim()
    .split(/[\\/]/)
    .pop()
    .replace(/\.(safetensors|ckpt|pt|pth|gguf|bin)$/i, "")
    .toLowerCase();

// MODEL-PAGE: the next test there is for one model: the "Test it" card about it, else the suggested tests of the Learning
// baseline when that is this model; without either, why. Without a key it asks the PC for what the answer needs.
export function nextTest({ key, tested }) {
  if (!key) return Promise.all([testedModels(), refreshSection("learned"), refreshSection("learning")]).then(([models]) => models);
  const learning = section("learning")?.body;
  if (!learning?.variables?.length) return { reason: "off" };
  const cards = (learned()?.cards || []).filter((card) => card.test?.model_key === key && card.acts.includes("test"));
  const card = cards.find((one) => testOffered(one, tested));
  if (card) return { title: card.title, hash: `#/learned/test/${card.id}` };
  if (learning.proposals?.length && modelKey(learning.model) === key) return { hash: "#/create/tests" };
  return cards.length ? { reason: "no picture", text: noStartText(cards[0]) } : { reason: "none" };
}

// ``recent``: only the newest groups could be looked through.
async function picturesOf(key) {
  const stored = await storedPictures({ model: key, limit: PICTURES });
  if (stored) return { pictures: testSources(stored), recent: false };
  const found = [];
  const { runs } = await api("/api/runs");
  for (const run of runs.slice(0, GROUPS)) {
    const sources = testSources(await loadRun(run.run_id));
    found.push(...sources.filter(({ item }) => modelKey(item.display?.model) === key));
    if (found.length >= PICTURES) break;
  }
  return { pictures: found.sort((a, b) => b.kept - a.kept).slice(0, PICTURES), recent: true };
}

// #/learned/test/:id - pick a picture made with the card's model; the builder then asks the PC.
export async function showCardTest(id, view) {
  const title = "Test it";
  if (!(await ready(view, title))) return;
  await refreshSection("learning");
  if (!view.alive()) return;
  const card = learned()?.cards.find((entry) => entry.id === id);
  if (!card || !card.test) return show(title, true, note("That card is no longer offered."));
  if (!section("learning")?.body?.variables?.length) {
    return show(title, true, note("The PC does not offer Learning tests now."));
  }
  const starts = startsOf(card);
  if (starts && !starts.length) return show(title, true, note(noStartText(card)));
  let pictures = [];
  let recent = false;
  if (!starts) {
    try {
      ({ pictures, recent } = await picturesOf(card.test.model_key));
    } catch {
      return view.alive() && show(title, true, note("The PC is not reachable from this phone."));
    }
  }
  if (!view.alive()) return;
  const chosen = { variable: card.test.variable, card: { id: card.id, revision: card.revision, title: card.title } };
  if (starts) return showStart(title, card, starts, chosen);
  show(
    title,
    true,
    el("p", { text: card.title }),
    note(
      pictures.length
        ? `Pick a picture made with ${card.test.model}. At most 16 pictures are made. Deleted pictures are not shown.`
        : `No ${recent ? "recent " : ""}picture on this phone that you have not deleted was made with ${card.test.model}.`,
    ),
    pictureGrid(pictures, "Test with picture", (item) => openTest(item, "", chosen)),
  );
}

// LEARNED-2: the PC's own pick (its newest proven picture of the model) with "Pick another" for the next one.
export function startNodes(card, starts, index, pickAnother, testWith) {
  const at = index % starts.length;
  const start = starts[at];
  const item = { library_id: start.library_id, sha256: start.sha256, kind: "image", variants: ["thumb"] };
  return [
    el("p", { text: card.title }),
    note(`The PC picked a picture made with ${card.test.model}${start.when ? ` on ${start.when}` : ""}. At most 16 pictures are made.`),
    el("div", { class: "learn-source" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" })]),
    note(`Picture ${at + 1} of ${starts.length}.`),
    el("div", { class: "sheet-actions" }, [
      starts.length > 1 ? button("Pick another", () => pickAnother(index + 1)) : null,
      button("Test with this picture", () => testWith(item), true),
    ]),
  ];
}

function showStart(title, card, starts, chosen, index = 0) {
  show(
    title,
    true,
    ...startNodes(card, starts, index, (next) => showStart(title, card, starts, chosen, next), (item) => openTest(item, "", chosen)),
  );
}
