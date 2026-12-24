// "Test a setting on this picture" (PHONE-CONTROL S8): one setting the PC's "learning" section offers, 2 to 8 values,
// 1 to 4 pictures per value, on the picture's own recipe with the same seeds for every variation. A number is a sweep
// from, to and step (how Learning makes one); a choice is the names ticked. The PC checks everything again.
// ``chosen.card`` (LOOP-3): a Learned card's "Test it", named in the request and at most 16 pictures.

import { section } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { checkButton } from "../../core/flow.js";
import { isStageGroup, membersOf, stageLabels } from "../../core/groups.js";
import { mediaUrl } from "../../core/media.js";
import { byLabel } from "../../core/pickerorder.js";
import { askTest } from "./ask.js";

const learning = () => section("learning")?.body || null;
const CARD_PICTURES = 16; // the PC's own bound for a suggested test

// The PC's own rule (design_estimate.range_values): every value from its index, two decimals.
export function sweep(from, to, step) {
  if (!(step > 0) || !(to >= from) || !Number.isFinite(from) || !Number.isFinite(to)) return [];
  const count = Math.floor((to - from) / step + 1e-9) + 1;
  if (count > 50) return [];
  return Array.from({ length: count }, (_, index) => Math.round((from + index * step) * 100) / 100);
}

const shown = (value) => String(value);

function numberInput(label, value, spec) {
  return el("input", {
    type: "number",
    inputmode: "decimal",
    value: String(value),
    min: String(spec.min),
    max: String(spec.max),
    step: String(spec.step),
    "aria-label": label,
  });
}

const field = (label, input) => el("label", { class: "learn-field" }, [el("span", { text: label }), input]);

// The inputs for one variable, with read() -> {values} or {problem}.
function valuesFor(spec, limits) {
  if (spec.kind === "choice") {
    const boxes = (spec.choices || []).map((choice) => {
      const input = el("input", { type: "checkbox", value: choice.id });
      return { input, label: choice.label, node: el("label", { class: "learn-tick" }, [input, el("span", { text: choice.label })]) };
    });
    return {
      nodes: [el("div", { class: "learn-choices", role: "group", "aria-label": `${spec.label} variations` }, byLabel(boxes).map((b) => b.node))],
      // In the PC's order, not the drawn one: it is the order the test's jobs run in.
      read: () => ({ values: boxes.filter((b) => b.input.checked).map((b) => b.input.value) }),
      onChange: () => {},
    };
  }
  // A first sweep of three round values a little above the lowest, which the owner then changes.
  const snap = (value) => Math.round(Math.round(value / spec.step) * spec.step * 100) / 100;
  const unit = Math.max(spec.step, snap((spec.max - spec.min) / 20));
  const start = Math.max(spec.min, Math.min(snap(spec.min + (spec.max - spec.min) * 0.15), spec.max - 2 * unit));
  const from = numberInput("From", start, spec);
  const to = numberInput("To", snap(start + 2 * unit), spec);
  const step = numberInput("Step", unit, spec);
  const line = el("p", { class: "muted", "aria-live": "polite" });
  const read = () => {
    const values = sweep(Number(from.value), Number(to.value), Number(step.value));
    if (spec.kind === "integer" && values.some((value) => !Number.isInteger(value))) {
      return { problem: `${spec.label} takes whole numbers.` };
    }
    return { values };
  };
  const onChange = () => {
    const found = read();
    const many = found.values && found.values.length > limits.values[1];
    line.textContent = found.problem || (many ? `More than ${limits.values[1]} variations.` : `Variations: ${(found.values || []).map(shown).join(" · ")}`);
  };
  onChange();
  return {
    nodes: [el("div", { class: "learn-range" }, [field("From", from), field("To", to), field("Step", step)]), line],
    read,
    onChange,
  };
}

// A decision the PC refused changed nothing.
const decided = (item, verdict) => item.decision?.verdict === verdict && item.state !== "refused" && item.state !== "rejected";

// The pictures a test can start from, kept ones first. A deleted picture's file has left the PC's output folder, so it
// is never offered. Of a job's stage versions (txt2img, +ADetailer) one is offered: the kept one (the later of two),
// else the latest not deleted. ``stage`` names a later stage's picture ("+ADetailer").
export function testSources(entries) {
  const found = entries.flatMap((entry) => {
    const labels = isStageGroup(entry) ? stageLabels(entry) : [""];
    const live = membersOf(entry)
      .map((item, index) => ({ item, stage: index ? labels[index] : "", kept: decided(item, "keep") }))
      .filter(({ item }) => item.kind === "image" && !decided(item, "delete"));
    const one = [...live].reverse().find((source) => source.kept) || live.at(-1);
    return one ? [one] : [];
  });
  return found.sort((a, b) => b.kept - a.kept);
}

// The picker's grid; each tile says whether it was kept and which stage's picture it is.
export function pictureGrid(sources, label, pick) {
  return el(
    "div",
    { class: "learn-grid" },
    sources.map(({ item, stage, kept }, index) => {
      const words = [kept ? "Kept" : "", stage].filter(Boolean).join(" ");
      return el(
        "button",
        { type: "button", class: "learn-pick", "aria-label": `${label} ${index + 1}`, onclick: () => pick(item) },
        [el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" }), words ? el("span", { text: words }) : null],
      );
    }),
  );
}

// item: a published picture. ``refusal`` is shown when the form comes back from the PC.
export function openTest(item, refusal = "", chosen = {}) {
  const body = learning();
  if (!body || !body.variables.length) return;
  const { limits } = body;
  const vary = el(
    "select",
    { "aria-label": "Vary" },
    body.variables.map((spec) => el("option", { value: spec.key, text: spec.label })),
  );
  vary.value = chosen.variable && body.variables.some((v) => v.key === chosen.variable) ? chosen.variable : body.variables[0].key;
  const images = el(
    "select",
    { "aria-label": "Pictures per variation" },
    Array.from({ length: limits.images[1] - limits.images[0] + 1 }, (_, i) => {
      const n = limits.images[0] + i;
      return el("option", { value: String(n), text: String(n) });
    }),
  );
  images.value = String(chosen.images || Math.min(2, limits.images[1]));
  const holder = el("div", {});
  const count = el("p", { class: "muted learn-count", "aria-live": "polite" });
  const error = el("p", { class: "error", role: "alert", text: refusal });
  let current = null;

  const recount = () => {
    const found = current.read();
    const n = (found.values || []).length;
    const pictures = n * Number(images.value);
    count.textContent = n ? `${pictures} picture${pictures === 1 ? "" : "s"} · ${n} jobs · rate them in Rate` : "";
  };
  const draw = () => {
    const spec = body.variables.find((v) => v.key === vary.value);
    current = valuesFor(spec, limits);
    holder.replaceChildren(...current.nodes);
    holder.oninput = holder.onchange = () => {
      current.onChange();
      recount();
    };
    recount();
  };
  vary.addEventListener("change", draw);
  images.addEventListener("change", recount);

  const send = () => {
    const found = current.read();
    const values = found.values || [];
    if (found.problem) return (error.textContent = found.problem);
    if (values.length < limits.values[0] || values.length > limits.values[1]) {
      return (error.textContent = `Choose ${limits.values[0]} to ${limits.values[1]} variations.`);
    }
    const card = chosen.card;
    if (card && values.length * Number(images.value) > CARD_PICTURES) {
      return (error.textContent = `A suggested test is at most ${CARD_PICTURES} pictures.`);
    }
    error.textContent = "";
    const params = { variable: vary.value, values, images_per_value: Number(images.value) };
    if (card) params.card = { id: card.id, revision: card.revision };
    const again = (text) => openTest(item, text || "", { variable: vary.value, images: Number(images.value), card });
    askTest(
      "Test a setting",
      { control: "learning_experiment", target: { item: { library_id: item.library_id, sha256: item.sha256 } }, params },
      again,
    );
  };

  sheet(
    el("h2", { text: "Test a setting on this picture" }),
    chosen.card ? el("p", { class: "muted", text: `For: ${chosen.card.title}` }) : null,
    el("div", { class: "learn-source" }, [
      el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" }),
      el("p", { class: "muted", text: "Its own settings used and seed; only the setting you choose changes, with the same seeds for every variation." }),
    ]),
    field("Vary", vary),
    holder,
    field("Pictures per variation", images),
    count,
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Close", onclick: closeSheet }),
      checkButton(send),
    ]),
  );
  draw();
}
