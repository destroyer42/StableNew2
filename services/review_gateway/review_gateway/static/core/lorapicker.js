// PHONE-LORA-PICKER: LoRAs for a picture, picked from a list. The prompt box is the one place they are kept: a pick is
// written into it as the PC's own <lora:name:weight> tag, and a tag typed by hand shows here too. The lists, the weight
// bounds and what is left out are the PC's "picture_loras" section; the PC checks every LoRA again before it queues.
// Without the section (an older PC or gateway) nothing is drawn, and tags are typed as before.

import { bus } from "./bus.js";
import { refreshSection, section } from "./catalog.js";
import { el } from "./dom.js";
import { loraLabels } from "./loralabels.js";

const SECTION = "picture_loras";
const TAG = /<\s*(?:lora|lyco)\s*:\s*([^<>:]+?)\s*:\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*>/gi;
const SHOWN = 40; // names drawn at once; the search finds the rest

const tidy = (number) => Math.round(number * 100) / 100;
const bare = (name) => String(name || "").replace(/^.*[\\/]/, "").replace(/ \[[^\]]*\]$/, "").replace(/\.(safetensors|ckpt|gguf|pt)$/i, "").toLowerCase();

export const lorasIn = (text) =>
  [...text.matchAll(TAG)].map((found) => ({ name: found[1], weight: Number(found[2]), at: found.index, length: found[0].length }));

// The list for a checkpoint: by the run's Checkpoint choice, by a picture's checkpoint name, else by model family.
function groupFor(body, { id, name, family }) {
  const listed = body.checkpoints.find((entry) => (id ? entry.id === id : name && bare(entry.name) === bare(name)));
  if (listed) return { group: body.groups[listed.group], sure: true };
  const known = !id && !name && family && body.groups.find((group) => group.family === family);
  return { group: known || null, sure: false };
}

function whyNone(body, group, target) {
  if (!group) {
    if (target.id || target.name) return "The PC has no LoRA list for this checkpoint.";
    return "Choose a checkpoint in the run's settings first; the LoRAs that fit it are listed then.";
  }
  if (group.note) return `No LoRA fits ${group.label}. ${group.note}`;
  return body.not_listed ? "No LoRA here can be picked from the phone." : "No LoRA is installed on this PC.";
}

// The names that hold what was typed, as buttons in ``list``: at most SHOWN, then how many more there are.
export function showNames(list, names, typed, pick) {
  const wanted = typed.trim().toLowerCase();
  const matches = names.filter((name) => name.toLowerCase().includes(wanted));
  list.replaceChildren(
    ...matches.slice(0, SHOWN).map((name) => el("button", { type: "button", text: name, hook: "lora.option", onclick: () => pick(name) })),
    ...(matches.length ? [] : [el("p", { class: "muted", text: "No LoRA has that name.", hook: "lora.none" })]),
    ...(matches.length > SHOWN ? [el("p", { class: "muted", text: `${matches.length - SHOWN} more: type part of a name.` })] : []),
  );
}

export function searchBox(changed) {
  const find = el("input", { type: "search", class: "lora-find", placeholder: "Find a LoRA", "aria-label": "Find a LoRA", hook: "lora.find" });
  find.addEventListener("input", changed);
  // Return in the search box must not leave the sheet; the list is already filtered.
  find.addEventListener("keydown", (event) => event.key === "Enter" && event.preventDefault());
  return find;
}

// ``box``: the prompt's textarea. ``target``: {id?, name?, family?}, the checkpoint the LoRAs must fit.
export function loraPicker(box, target) {
  const node = el("div", { class: "lora-picker", hook: "lora.picker" });
  const chosen = el("div", { "aria-live": "polite" });
  const said = el("p", { class: "error", role: "alert" });
  const find = searchBox(() => drawList());
  const list = el("div", { class: "lora-list", hook: "lora.list" });
  const about = el("p", { class: "muted", hook: "lora.about" });
  const add = el("details", { hook: "lora.add" }, [el("summary", { text: "Add a LoRA" }), find, list, about]);
  let drawn = null; // the names on screen: a changed weight must not rebuild the row under the thumb
  let writing = false;

  const body = () => section(SECTION)?.body || null;
  const found = () => groupFor(body(), target);
  const bounds = () => {
    const { group } = found();
    return group ? [group.minimum, group.maximum] : [-10, 10];
  };
  const clamp = (value) => {
    const [low, high] = bounds();
    return tidy(Math.min(high, Math.max(low, value)));
  };

  function write(text) {
    if (box.maxLength > 0 && text.length > box.maxLength) {
      said.textContent = "The prompt is too long for another LoRA.";
      return;
    }
    said.textContent = "";
    writing = true;
    box.value = text;
    box.dispatchEvent(new Event("input"));
    writing = false;
    draw();
  }
  function setWeight(place, value) {
    const tag = lorasIn(box.value)[place];
    if (!tag || !Number.isFinite(value)) return draw();
    write(`${box.value.slice(0, tag.at)}<lora:${tag.name}:${clamp(value)}>${box.value.slice(tag.at + tag.length)}`);
  }
  function remove(place) {
    const tag = lorasIn(box.value)[place];
    if (!tag) return draw();
    const before = box.value.slice(0, tag.at).trimEnd();
    const after = box.value.slice(tag.at + tag.length).trimStart();
    // "a, <tag>, b" keeps one comma.
    write([before, before.endsWith(",") || !before ? after.replace(/^,\s*/, "") : after].filter(Boolean).join(after.startsWith(",") && !before.endsWith(",") ? "" : " "));
  }
  const pick = (name) => {
    const text = box.value.trimEnd();
    write(`${text}${text ? " " : ""}<lora:${name}:${clamp(body().default)}>`);
  };

  function row(tag, place) {
    const step = body().step;
    const weight = el("input", { type: "number", inputmode: "decimal", step: String(step), "aria-label": `Weight of ${tag.name}`, hook: "lora.weight" });
    weight.addEventListener("change", () => setWeight(place, weight.value === "" ? NaN : Number(weight.value)));
    const nudge = (by) => () => setWeight(place, lorasIn(box.value)[place].weight + by);
    return el("div", { class: "lora-chosen", hook: "lora.chosen" }, [
      el("p", { text: tag.name }),
      el("div", { class: "lora-weight" }, [
        el("button", { type: "button", text: "−", "aria-label": `Lower the weight of ${tag.name}`, hook: "lora.less", onclick: nudge(-step) }),
        weight,
        el("button", { type: "button", text: "+", "aria-label": `Raise the weight of ${tag.name}`, hook: "lora.more", onclick: nudge(step) }),
        el("button", { type: "button", class: "lora-remove", text: "Remove", "aria-label": `Remove ${tag.name}`, hook: "lora.remove", onclick: () => remove(place) }),
      ]),
    ]);
  }

  function drawList() {
    const { group, sure } = found();
    const names = group ? group.fits.map((place) => body().loras[place]) : [];
    find.hidden = !names.length;
    if (!names.length) {
      list.replaceChildren();
      about.textContent = whyNone(body(), group, target);
      return;
    }
    const picked = new Set(lorasIn(box.value).map((tag) => tag.name.toLowerCase()));
    showNames(list, names.filter((name) => !picked.has(name.toLowerCase())), find.value, pick);
    about.textContent = [
      sure ? `These fit ${group.label}.` : `These fit ${group.label}. The run uses the PC's own checkpoint unless you choose one in its settings.`,
      group.note,
      body().not_listed ? `${body().not_listed} more cannot be picked from the phone.` : "",
    ].filter(Boolean).join(" ");
  }

  function draw() {
    node.hidden = !body();
    if (node.hidden) return;
    const tags = lorasIn(box.value);
    const names = JSON.stringify(tags.map((tag) => tag.name));
    if (names !== drawn) {
      drawn = names;
      chosen.replaceChildren(...tags.map(row));
      drawList();
    }
    chosen.querySelectorAll("input").forEach((input, place) => (input.value = String(tags[place].weight)));
  }

  box.addEventListener("input", () => !writing && draw());
  node.append(chosen, said, add, loraLabels());
  draw();
  // A LoRA that got its label is in the lists of the models it fits from then on.
  const relisted = (name) => {
    if (!node.isConnected) return bus.off("catalog:changed", relisted);
    if (name !== SECTION) return;
    drawn = null;
    draw();
  };
  bus.on("catalog:changed", relisted);
  refreshSection(SECTION)
    .then(() => {
      drawn = null;
      draw();
    })
    .catch(() => {}); // an older gateway has none
  return node;
}
