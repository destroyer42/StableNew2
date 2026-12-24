// A pack row's variations for this run (PHONE-PACK-VARIATIONS): the values of the pack's [[name]] slots, new slots and
// the PC's AI ideas, inside the row's "words for this run" sheet. Nothing is applied without a tap, the pack stays as
// it is, and the PC checks every value again.

import { aiState, askAi, keptAsk, resumeAi } from "../../core/aiask.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";

export const MAX_ROW_VARIATIONS = 64; // src/app/phone_control/pack_variations.py
const MAX_NEW = 4;
const NAME = /^[A-Za-z0-9_\- ]{1,64}$/;
const MARKER = /\[\[([a-zA-Z0-9_\- ]+)\]\]/g;
const WORDS = {
  nothing_usable: "None of the AI's ideas passed the PC's checks. Ask again, perhaps in other words.",
  source_changed: "The pack changed on the PC. Open it again, then ask.",
  choice_unavailable: "The PC does not offer this pack or row now.",
  size_unsupported: "This row or its slots are too long for the AI to add to. Add variations by hand.",
  operation_unsupported: "This pack has too many slots to vary from the phone.",
  prompt_required: "Write the prompt first.",
};

const spelled = (name) => name.trim().toLowerCase().replace(/[^a-z0-9]/g, "");
const marked = (...texts) => new Set(texts.flatMap((text) => [...text.matchAll(MARKER)].map((found) => spelled(found[1]))));
const bare = (text) => text.replace(MARKER, "").replace(/[\s,]+/g, "");
const same = (a, b) => a.length === b.length && a.every((value, index) => value === b[index]);
const count = (number, word) => `${number} ${word}${number === 1 ? "" : "s"}`;

// The jobs one batch run of a row makes: ``changes`` is {name: values} for the slots the run changed in it.
export function rowCount(meta, changes) {
  const entries = Object.entries(changes || {});
  if (!entries.length) return meta.plain_variations;
  const own = new Set(meta.slots.map((slot) => slot.name));
  const kept = meta.slots.reduce((total, slot) => total * (changes[slot.name]?.length ?? slot.count), 1);
  return entries.reduce((total, [name, values]) => (own.has(name) ? total : total * values.length), kept);
}

const button = (text, onclick) => el("button", { type: "button", text, onclick });
const muted = (text) => el("p", { class: "muted", text });

// An input and its button; ``take`` returns false to leave the words in the box. Enter does the same as the button.
function adder(label, max, action, take) {
  const input = el("input", { type: "text", maxlength: String(max), placeholder: label, "aria-label": label });
  const add = () => {
    const value = input.value.trim();
    if (value && take(value) !== false) input.value = "";
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      add();
    }
  });
  return el("div", { class: "variation-add" }, [input, button(action, add)]);
}

function chips(values, on, toggle) {
  return el(
    "div",
    { class: "chips" },
    values.map((value) => {
      const chip = button(value, () => {
        const next = chip.getAttribute("aria-pressed") !== "true";
        chip.setAttribute("aria-pressed", String(next));
        toggle(value, next);
      });
      chip.setAttribute("aria-pressed", String(on(value)));
      return chip;
    }),
  );
}

// {node, read()} for one row, or null when the PC or the gateway is older. ``boxes`` are the sheet's two word boxes.
// ask() asks the AI unless an ask is already kept, and brings its ideas into view. read() gives {slots: {name: values}} of what differs from the pack, or {error}.
export function variationFields({ pack, meta, row, changes, boxes }) {
  if (!meta?.slots) return null;
  const own = new Map(meta.slots.map((slot) => [slot.name, slot]));
  const slots = new Map(); // name -> {values: every value shown, off: the unticked ones}
  const slot = (name) => {
    if (!slots.has(name)) slots.set(name, { values: [...(own.get(name)?.values || [])], off: new Set() });
    return slots.get(name);
  };
  for (const [name, values] of Object.entries(changes || {})) {
    const found = slot(name);
    for (const value of values) if (!found.values.includes(value)) found.values.push(value);
    for (const value of found.values) if (!values.includes(value)) found.off.add(value);
  }
  const ticked = (name) => slots.get(name).values.filter((value) => !slots.get(name).off.has(value));
  const inWords = () => marked(boxes.positive.value, boxes.negative.value);

  // What differs from the pack now: a new slot counts only while its marker is in the words.
  const differences = () => {
    const words = inWords();
    const found = {};
    for (const name of slots.keys()) {
      const pick = ticked(name);
      if (own.has(name)) {
        if (!own.get(name).fixed && !same(pick, own.get(name).values)) found[name] = pick;
      } else if (words.has(spelled(name))) found[name] = pick;
    }
    return found;
  };

  const list = el("div", { class: "variation-slots" });
  const total = el("p", { class: "pack-count", "aria-live": "polite" });
  const error = el("p", { class: "error", role: "alert" });
  // A pack with no limit of its own may run fewer than every combination until the run changes one.
  const every = meta.slots.reduce((product, item) => product * item.count, 1);
  const recount = () => {
    const changed = differences();
    const jobs = rowCount(meta, changed);
    const over = jobs > MAX_ROW_VARIATIONS ? ` (at most ${MAX_ROW_VARIATIONS})` : "";
    const held = !Object.keys(changed).length && jobs < every;
    const why = held ? `. The pack runs ${jobs} of its ${every} combinations; changing a variation here runs every ticked one.` : "";
    total.textContent = `This row: ${count(jobs, "variation")}${over}${why}`;
  };

  const addValue = (name, value) => {
    const found = slot(name);
    if (!found.values.includes(value)) found.values.push(value);
    found.off.delete(value);
  };
  const slotNode = (name) => {
    const fixed = own.get(name)?.fixed;
    const head = `[[${name}]]${own.has(name) ? "" : " (new)"}`;
    if (fixed) {
      return el("fieldset", { class: "variation-slot" }, [
        el("legend", { text: head }),
        muted(`${count(own.get(name).count, "variation")}, as the pack has them.`),
      ]);
    }
    const found = slot(name);
    const toggle = (value, on) => {
      if (on) found.off.delete(value);
      else found.off.add(value);
      recount();
    };
    return el("fieldset", { class: "variation-slot" }, [
      el("legend", { text: head }),
      chips(found.values, (value) => !found.off.has(value), toggle),
      adder(`Add a variation to ${name}`, 200, "Add variation", (value) => {
        addValue(name, value);
        draw();
      }),
    ]);
  };

  // The slots the words use, then any the run changed.
  const shown = () => {
    const words = inWords();
    const used = meta.slots.filter((item) => words.has(spelled(item.name)) || slots.has(item.name)).map((item) => item.name);
    return [...used, ...[...slots.keys()].filter((name) => !own.has(name) && words.has(spelled(name)))];
  };
  let drawn = "";
  const draw = () => {
    const names = shown();
    drawn = names.join("/");
    list.replaceChildren(...names.map(slotNode));
    recount();
  };
  const wordsChanged = () => (shown().join("/") === drawn ? recount() : draw());
  boxes.positive.addEventListener("input", wordsChanged);
  boxes.negative.addEventListener("input", wordsChanged);

  const fresh = () => [...slots.keys()].filter((name) => !own.has(name) && inWords().has(spelled(name)));
  // Puts a new slot into the words and the list; ``words`` are the prompt with its marker already placed.
  const addSlot = (name, values, words) => {
    error.textContent = "";
    const taken = [...own.keys(), ...fresh()].some((other) => spelled(other) === spelled(name));
    const problem =
      (!NAME.test(name) || !spelled(name) ? "A slot name is letters, numbers, spaces, - or _." : "") ||
      (taken ? `[[${name}]] is already a slot.` : "") ||
      (fresh().length >= MAX_NEW ? `At most ${MAX_NEW} new slots in a row.` : "") ||
      (boxes.positive.value.length + name.length + 6 > Number(boxes.positive.maxLength) ? "The prompt is too long." : "");
    if (problem) {
      error.textContent = problem;
      return false;
    }
    const before = boxes.positive.value;
    const placed = words && bare(words) === bare(before);
    boxes.positive.value = placed ? words : `${before.replace(/[\s,]+$/, "")}, [[${name}]]`;
    slots.delete(name);
    for (const value of values) addValue(name, value);
    slot(name);
    draw();
    return true;
  };

  // One AI idea: its values to tick, then one button that takes the ticked ones.
  const idea = (item) => {
    const pick = new Set(item.values);
    const known = own.has(item.name);
    const note = el("p", { class: "setting-from" });
    const take = () => {
      const values = item.values.filter((value) => pick.has(value));
      if (!values.length) return void (note.textContent = "Tick at least one variation.");
      if (known) {
        for (const value of values) addValue(item.name, value);
        draw();
      } else if (!addSlot(item.name, values, item.positive)) return void (note.textContent = error.textContent);
      note.textContent = "Added for this run.";
    };
    const toggle = (value, on) => (on ? pick.add(value) : pick.delete(value));
    return el("div", { class: "variation-idea" }, [
      el("p", { text: known ? `More for [[${item.name}]]` : `New slot [[${item.name}]]` }),
      item.positive ? muted(item.positive) : null,
      item.why ? muted(item.why) : null,
      chips(item.values, (value) => pick.has(value), toggle),
      button(known ? "Add these variations" : "Add this slot", take),
      note,
    ]);
  };

  const panel = el("div", { class: "variation-ideas" });
  const wish = el("input", { type: "text", maxlength: "300", placeholder: "What should vary? (optional)", "aria-label": "What should vary" });
  const params = () => {
    const words = boxes.positive.value;
    return {
      row: row.index,
      ...(wish.value.trim() ? { text: wish.value.trim() } : {}),
      ...(words.trim() !== row.positive.trim() ? { settings: { positive: words } } : {}),
    };
  };
  const ask = {
    target: { pack: pack.id, digest: pack.digest },
    about: ["pack", pack.id, pack.digest, row.index],
    form: "pack_row",
    kind: "slot_proposal",
    panel,
    params,
    draw: (result) => (result.variations || []).map(idea),
    again: () => void askAi(ask),
    idle: () => panel.replaceChildren(),
    words: WORDS,
  };

  draw();
  const kept = keptAsk(ask);
  if (kept) resumeAi(ask, kept);

  const node = el("div", { class: "variations" }, [
    helped(el("h3", { text: "Variations for this run" }), "prompts.pack.variations"),
    muted("Each [[name]] in the prompt takes every ticked variation, one picture each."),
    list,
    adder("New slot name", 64, "Add slot", (name) => addSlot(name, [])),
    total,
    error,
    wish,
    el("div", { class: "variation-add" }, [el("button", { type: "button", text: t("create.row_ask"), hook: "create.ask_ai", onclick: ask.again }), aiState()]),
    panel,
  ]);

  const read = () => {
    const found = differences();
    for (const [name, values] of Object.entries(found)) {
      if (!values.length) return { error: `Add or tick a variation for [[${name}]], or take [[${name}]] out of the prompt.` };
    }
    if (rowCount(meta, found) > MAX_ROW_VARIATIONS) {
      return { error: `A row takes at most ${MAX_ROW_VARIATIONS} variations: untick some.` };
    }
    return { slots: found };
  };
  const askNow = () => {
    if (!kept) ask.again();
    panel.scrollIntoView({ block: "nearest" });
  };
  return { node, read, ask: askNow };
}
