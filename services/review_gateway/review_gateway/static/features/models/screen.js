// The list of models and the page of one: five questions, each answered with what the PC sent. Nothing is worked out here:
// what is not known says so, and when two sources disagree both are shown.

import { el, show } from "../../core/dom.js";
import { withInfo } from "../../core/helpinfo.js";
import { slots } from "../../core/slots.js";
import { COPY, fill } from "./copy.js";
import { kept, newest } from "./data.js";

const LOOK_AGAIN_MS = 5000; // while the PC is still reading
const BLOCKS = [["keep_rate", "ratings", "works"], ["best_settings", "settings_used", "limits"], ["speed", "lora"], ["failures"]];
let sortBy = "high";
let needle = "";

const note = (text, hook) => el("p", { class: "muted", text, hook });
const go = (hash) => () => (location.hash = hash);
const pageOf = (model) => `#/model/${encodeURIComponent(model.id)}`;

// --- the list -----------------------------------------------------------------------------------------------------

const decisions = (keep) => keep.kept + keep.deleted;

function rateText({ keep }) {
  if (!keep) return COPY.unknown;
  if (keep.few) return fill(COPY.few, { decisions: decisions(keep) });
  return fill(COPY.rate, { percent: Math.round((100 * keep.kept) / decisions(keep)), decisions: decisions(keep) });
}

// A rate on few decisions says little, so it comes after the others whichever way they are sorted, and no rate last.
function sorted(models) {
  const name = (a, b) => a.name.localeCompare(b.name);
  if (sortBy === "name") return [...models].sort(name);
  const group = ({ keep }) => (!keep ? 2 : keep.few ? 1 : 0);
  const rate = ({ keep }) => (keep ? keep.kept / decisions(keep) : 0);
  const way = sortBy === "low" ? 1 : -1;
  return [...models].sort((a, b) => group(a) - group(b) || way * (rate(a) - rate(b)) || name(a, b));
}

const rowOf = (model) =>
  el("button", { type: "button", class: "wide model-row", hook: "models.row", "data-model": model.id, onclick: go(pageOf(model)) }, [
    el("strong", { text: model.name }),
    el("span", { class: "muted", text: rateText(model) }),
  ]);

function list(found, offline, above = null) {
  const result = el("div", {});
  const count = note("", "models.count");
  const find = el("input", { type: "search", value: needle, placeholder: COPY.find, "aria-label": COPY.find, hook: "models.find", oninput: draw });
  const sort = el("select", { "aria-label": COPY.sort, hook: "models.sort", onchange: draw }, Object.entries(COPY.sorts).map(([value, text]) => el("option", { value, text })));
  sort.value = sortBy;
  function draw() {
    needle = find.value;
    sortBy = sort.value;
    const wanted = needle.trim().toLowerCase();
    const shown = found.models.filter((model) => model.name.toLowerCase().includes(wanted));
    count.textContent = fill(COPY.count, { shown: shown.length, all: found.models.length });
    result.replaceChildren(...(shown.length ? sorted(shown).map(rowOf) : [note(COPY.none, "models.none")]));
  }
  draw();
  show(COPY.title, true, above, ...aboutCopy(found, offline), el("div", { class: "model-bar" }, [find, sort]), count, result, ...gapNodes(found.gaps));
}

// What the files and the catalogue do not share, each under its own heading.
const gapList = (names, heading, hook) =>
  names?.length
    ? el("section", { class: "model-answer", hook }, [withInfo(el("h3", { text: heading }), "learning.model_gaps"), el("p", { text: names.join(", ") })])
    : null;

const gapNodes = (gaps) => [gapList(gaps?.no_file, COPY.noFile, "models.no-file"), gapList(gaps?.no_record, COPY.noRecord, "models.no-record")];

function aboutCopy(found, offline) {
  const when = new Date(found.at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  return [offline ? note(fill(COPY.kept, { when }), "models.kept") : null, ...found.problems.map((problem) => note(problem, "models.problem"))];
}

// --- one model ----------------------------------------------------------------------------------------------------

const factView = (fact) =>
  el("div", { class: "model-fact", hook: "models.fact" }, [
    el("p", { text: fact.text }),
    COPY.scopes[fact.scope] ? el("p", { class: "model-scope", hook: "models.scope", text: COPY.scopes[fact.scope] }) : null,
    el("p", { class: "muted", text: [fact.source, fact.when].filter(Boolean).join(" · ") }),
  ]);

const answerView = (answer) =>
  el("section", { class: "model-answer", hook: `models.${answer.ask}`, "data-state": answer.state }, [
    el("h3", { text: COPY.asks[answer.ask] || answer.ask }),
    answer.state === "not known" ? el("p", { text: COPY.unknown }) : null,
    answer.state === "clash" ? el("p", { class: "model-clash", hook: "models.clash", text: COPY.clash }) : null,
    ...answer.facts.map(factView),
    answer.more ? note(fill(COPY.more, { count: answer.more })) : null,
  ]);

// What the PC's Model evidence window lists for this model: its first choice and the alternatives. Read only.
function pcTests(list) {
  if (!list) return [];
  if (!list.cards.length) return [el("p", { hook: "models.next-none", text: list.status })];
  const card = (one) =>
    el("div", { class: "model-fact", hook: "models.next-test" }, [
      el("strong", { text: one.title }),
      one.purpose ? el("p", { text: one.purpose }) : null,
      el("p", { class: "muted", text: [one.state, one.why].filter(Boolean).join(" · ") }),
    ]);
  return [...list.cards.map(card), list.more ? note(fill(COPY.more, { count: list.more })) : null];
}

// The phone's own way to a next test (Learn answers), never a new one. Without one, why not.
function nextNodes(model, tested) {
  const [next] = slots.ask("model.next", { key: model.key, tested });
  if (next?.hash) {
    const text = next.title ? COPY.test : COPY.tests;
    return [el("p", { text: next.title || COPY.suggested }), el("button", { type: "button", class: "wide primary", hook: "models.test", text, onclick: go(next.hash) })];
  }
  const ready = model.next?.cards.some((card) => card.ready);
  if (ready && next?.reason !== "off") return [el("p", { hook: "models.on-pc", text: COPY.onPc })];
  const fixed = model.fixed.length ? `${fill(COPY.fixed, { names: model.fixed.join(", ") })} ` : "";
  const reasons = { off: COPY.noTests, "no picture": next?.text, none: fixed + COPY.noTest };
  const why = model.next && !ready && next?.reason !== "off" ? model.next.status : reasons[next?.reason];
  return [el("p", { hook: "models.no-test", text: why || COPY.noTests })];
}

function page(model, found, offline) {
  const next = el("div", {}, nextNodes(model, null));
  const listed = pcTests(model.next);
  const about = model.next ? [withInfo(el("p", { class: "muted", text: COPY.pcList }), "learning.next_tests")] : [];
  const answers = new Map(model.answers.map((answer) => [answer.ask, answer]));
  const block = (title, index, nodes) => el("article", { class: "model-block", hook: `models.block-${index + 1}` }, [el("h2", { text: `${index + 1}. ${title}` }), ...nodes]);
  show(
    model.name,
    true,
    ...aboutCopy(found, offline),
    ...BLOCKS.map((asks, index) => block(COPY.questions[index], index, asks.map((ask) => answers.get(ask)).filter(Boolean).map(answerView))),
    block(COPY.questions[4], 4, [...about, ...listed, next]),
    el("button", { type: "button", class: "wide", hook: "models.all", text: COPY.all, onclick: go("#/models") }),
  );
  return (tested) => next.replaceChildren(...nextNodes(model, tested));
}

async function showPage(model, found, offline, view) {
  const redraw = page(model, found, offline);
  const [tested] = await Promise.all(slots.ask("model.next", {}));
  if (view.alive()) redraw(tested);
}

// --- the routes ---------------------------------------------------------------------------------------------------

// Draws what this phone has at once, then the PC's newest; while the PC is still reading it looks again by itself.
async function open(view, title, draw) {
  const before = kept();
  if (before) draw(before, !navigator.onLine);
  else show(title, true, note(COPY.loading));
  for (let maxAge; ; maxAge = 0) {
    const { found, state, offline } = await newest(maxAge);
    if (!view.alive()) return;
    if (found?.models.length) {
      if (!before || offline || found.copy !== before.copy) draw(found, offline);
      return;
    }
    show(title, true, note(found ? COPY.empty : COPY[state], "models.message"));
    if (found || state !== "reading") return;
    await new Promise((resolve) => setTimeout(resolve, LOOK_AGAIN_MS));
    if (!view.alive()) return;
  }
}

export const showList = (view) => open(view, COPY.title, (found, offline) => list(found, offline));

const same = (id, value) => id === value || encodeURIComponent(id) === value;

export const showModel = (id, view) =>
  open(view, COPY.title, (found, offline) => {
    const model = found.models.find((one) => same(one.id, id));
    if (model) void showPage(model, found, offline, view);
    else list(found, offline, note(COPY.gone, "models.message"));
  });

// From a row of Analytics: the model its catalogue entry is about, by the PC's own joining rule.
export const showEntry = (entry, view) =>
  open(view, COPY.title, (found, offline) => {
    const models = found.models.filter((model) => model.entries.some((id) => same(id, entry)));
    if (models.length === 1) void showPage(models[0], found, offline, view);
    else if (models.length) list({ ...found, models }, offline, note(COPY.manyEntry, "models.message"));
    else list(found, offline, note(COPY.noEntry, "models.message"));
  });
