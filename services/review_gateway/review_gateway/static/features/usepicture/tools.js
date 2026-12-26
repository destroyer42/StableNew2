// PHONE-PICTURE-TOOLS: the tool cards, then one form: the words, the model, and the numbers folded away. The PC fills
// the form in (a prepare without words answers with it), makes the map, and says what it would queue; only "Queue"
// admits it. With the PC away the words wait on the phone and the PC fills in the rest.
// "Change a part" (slice 2) has a picture to paint on above the words; it is there when the PC sends "paint_part".

import { idempotencyKey } from "../../core/api.js";
import { pcAway, sendRequest, waitFor } from "../../core/ask.js";
import { savedListNote } from "../../core/backends.js";
import { bus } from "../../core/bus.js";
import { refusalText, section } from "../../core/catalog.js";
import { settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { backButton, checkButton, checkWithPc, notSent, queueForLater, stepLine } from "../../core/flow.js";
import { actionCard } from "../../core/kit/card.js";
import { drawOn } from "../../core/kit/draw.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";

export const ACTION = "use_picture";
const PART = "part";
const MAX_WORDS = 4000;
const OWN = new Set(["tool", "positive", "checkpoint"]); // drawn here, not by the settings form

const body = () => section("use_picture")?.body;
const partBody = () => section("paint_part")?.body;
export const offered = () => Boolean(body()?.tools?.length);

const nameOf = (tool) => t(`usepicture.${tool}.title`);
const actions = (...buttons) => el("div", { class: "sheet-actions" }, buttons);
const close = () => el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "usepicture.close" });
const head = (item, title) =>
  el("div", { class: "from-head" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "" }), el("h2", { text: title })]);
const requestFor = (item) => ({ action: ACTION, library_id: item.library_id, sha256: item.sha256 });

export function openTools(item) {
  const card = (name, reason, open) =>
    actionCard({ title: nameOf(name), summary: t(`usepicture.${name}.summary`), reason, hook: `usepicture.do-${name}`, open });
  const part = partBody();
  const tools = [...(body()?.tools || []), ...(part ? [{ ...part, id: PART }] : [])];
  const cards = tools.map((tool) => card(tool.id, tool.available ? "" : tool.why, () => void start(item, tool.id)));
  const larger = () => {
    closeSheet(); // the shapes have their own sheet
    bus.emit("item:suggest", { item, action: "aspect_ratio", open: true });
  };
  sheet(
    head(item, t("usepicture.title")),
    el("p", { class: "muted", text: t("usepicture.intro") }),
    el("div", { class: "from-choices", role: "group", "aria-label": t("usepicture.title"), hook: "usepicture.tools" }, [
      ...cards,
      card("larger", "", larger),
    ]),
    actions(close()),
  );
}

const entry = (set, key) => set?.settings.find((spec) => spec.key === key);
const whyNot = (answer) => t("usepicture.refused", { why: answer.receipt?.result?.[ACTION]?.why || refusalText(answer) });

function say(item, tool, text, back = () => openTools(item)) {
  return sheet(head(item, nameOf(tool)), el("p", { class: "muted", text, role: "status" }), actions(backButton(back), close()));
}

// Asks the PC for the filled-in form. It has no words in it, so it queues nothing and makes no map.
async function start(item, tool) {
  const node = say(item, tool, t("usepicture.loading"));
  const alive = () => document.getElementById("sheet") === node;
  if (await pcAway()) return alive() && form(item, { tool, words: "", values: {}, set: null });
  try {
    const params = { step: "prepare", settings: { tool } };
    const sent = await sendRequest({ ...requestFor(item), params, idempotency_key: idempotencyKey() });
    const answer = await waitFor(sent.record_id, alive);
    if (!answer) return;
    if (answer.state === "pending") return form(item, { tool, words: "", values: {}, set: null });
    const set = answer.receipt?.settings;
    if (answer.receipt?.detail !== "prompt_required" || !entry(set, "positive")) {
      return say(item, tool, answer.state === "refused" ? whyNot(answer) : t("usepicture.outdated"));
    }
    form(item, { tool, words: entry(set, "positive").value || "", values: {}, set });
  } catch (error) {
    if (!alive()) return;
    if (!error.status) return form(item, { tool, words: "", values: {}, set: null });
    say(item, tool, notSent(error));
  }
}

function modelField(state) {
  const spec = entry(state.set, "checkpoint");
  const models = spec?.choices || (state.tool === PART ? partBody() : body())?.models || [];
  const select = el("select", { hook: "usepicture.model" }, [
    ...(spec ? [] : [el("option", { value: "", text: t("usepicture.model_pc") })]),
    ...models.map(({ id, label }) => el("option", { value: id, text: label })),
  ]);
  select.value = state.model ?? spec?.default ?? "";
  select.addEventListener("change", () => (state.model = select.value));
  return el("label", { class: "usepicture-field" }, [el("span", { text: t("usepicture.model") }), select, savedListNote()]);
}

// The last drawing stays with its picture, so a tap beside the sheet loses nothing and other words can be tried on it.
let painted = {};
const painter = (item, state) =>
  drawOn({
    src: mediaUrl(item, item.variants.includes("preview") ? "preview" : "original"),
    value: state.drawing,
    onChange: (drawing) => {
      state.drawing = drawing;
      painted = { sha256: item.sha256, drawing };
    },
  }).node;

// ``state``: {tool, words, model?, values, set, drawing?}; ``set`` is the PC's form, or null while it is away.
function form(item, state) {
  const { set } = state;
  const away = !set;
  const part = state.tool === PART;
  if (part && painted.sha256 === item.sha256) state.drawing = painted.drawing;
  const words = el("textarea", { rows: part ? "2" : "5", maxlength: String(MAX_WORDS), hook: "usepicture.words" });
  words.value = state.words;
  const rest = set && { ...set, settings: set.settings.filter((spec) => !OWN.has(spec.key)) };
  const more = settingFields(rest, state.values, { context: { item, action: ACTION } });
  const error = el("p", { class: "error", role: "alert" });
  words.addEventListener("input", () => {
    state.words = words.value;
    error.textContent = "";
  });
  const draft = draftId(item, `usepicture-${state.tool}`);
  const typed = keepText(draft, { words }, { base: { words: "" } });
  const go = () => {
    if (part && !state.drawing) return (error.textContent = t("usepicture.part_paint"));
    if (!state.words.trim()) return (error.textContent = t(part ? "usepicture.part_needed" : "usepicture.words_needed"));
    state.values = more ? more.read() : {};
    const settings = { ...state.values, tool: state.tool, positive: state.words };
    if (state.model) settings.checkpoint = state.model;
    const params = { settings, ...(set ? { settings_version: set.settings_version } : {}), ...(part ? { drawing: state.drawing } : {}) };
    if (away) (dropDraft(draft), queueForLater(requestFor(item), params));
    else check(item, state, params);
  };
  const usual = away ? "usepicture.words_away" : state.words ? "usepicture.words_hint" : "";
  const hint = part ? (away ? "usepicture.part_away" : "usepicture.part_hint") : usual;
  sheet(
    head(item, nameOf(state.tool)),
    stepLine(0, { away }),
    part ? painter(item, state) : null,
    typed.line,
    el("label", { class: "usepicture-field" }, [el("span", { text: t(part ? "usepicture.part_words" : "usepicture.words") }), words]),
    hint ? el("p", { class: "muted", text: t(hint) }) : null,
    modelField(state),
    more?.node,
    error,
    actions(backButton(() => openTools(item)), checkButton(go, away)),
  );
}

function check(item, state, params) {
  const request = requestFor(item);
  const back = () => form(item, state);
  return checkWithPc({
    title: nameOf(state.tool),
    params,
    slow: state.tool === PART ? "" : t("usepicture.making"), // a map takes the PC some seconds
    admitted: { items: [item], action: ACTION },
    request,
    later: () => (dropDraft(draftId(item, `usepicture-${state.tool}`)), queueForLater(request, params)),
    back,
    refused: (answer) => say(item, state.tool, whyNot(answer), back),
    done: () => (dropDraft(draftId(item, `usepicture-${state.tool}`)), { title: nameOf(state.tool), text: t("usepicture.queued") }),
  });
}
