// LORA-LABEL-IN-APP: under the LoRA picker, what each LoRA is labelled for. The PC does everything: it looks new LoRAs up,
// reads their files and keeps the labels. This asks it, shows its "lora_labels" section, and names a model by hand.
// Without the section (an older PC or gateway) nothing is drawn.

import { idempotencyKey } from "./api.js";
import { sendRequest, waitFor } from "./ask.js";
import { bus } from "./bus.js";
import { refreshSection, refusalText, section } from "./catalog.js";
import { el } from "./dom.js";
import { notSent } from "./flow.js";
import { info, withInfo } from "./helpinfo.js";
import { t } from "./labels.js";

const NAME = "lora_labels";
const SHOWN = 40; // names drawn at once; the search finds the rest
const AGAIN_MS = 4000;
const TRIES = 8; // how often the lists are read again after a change, until they show it

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

export function loraLabels() {
  const node = el("details", { class: "lora-labels", hook: "loralabels.box" });
  const title = el("summary", { hook: "loralabels.title" });
  const about = el("p", { class: "muted" });
  const run = el("button", { type: "button", hook: "loralabels.run", onclick: () => ask({ act: body().running ? "stop" : "look_up" }) });
  const status = el("p", { class: "muted", role: "status", hook: "loralabels.status" });
  const said = el("p", { class: "muted", role: "status", hook: "loralabels.said" });
  const find = el("input", { type: "search", class: "lora-find", placeholder: "Find a LoRA", "aria-label": "Find a LoRA to label", hook: "loralabels.find" });
  const list = el("div", { class: "lora-list", hook: "loralabels.list" });
  const more = el("p", { class: "muted" });
  node.append(title, about, el("div", { class: "help-row" }, [run, info("image.lora_labels")]), status, find, said, list, more);

  let open = ""; // the LoRA whose model is being chosen
  let busy = false;
  let timer = 0;

  const body = () => section(NAME)?.body || null;

  async function ask(params) {
    if (busy) return;
    busy = true;
    said.textContent = t("flow.sending");
    draw();
    const before = section(NAME)?.revision;
    try {
      const { record_id: recordId } = await sendRequest({ control: NAME, target: {}, params: { step: "queue", ...params }, idempotency_key: idempotencyKey() });
      const answer = await waitFor(recordId, () => node.isConnected);
      if (!answer) return;
      const told = answer.receipt?.result?.[NAME]?.text;
      if (answer.state === "pending") said.textContent = t("flow.silent");
      else if (answer.state !== "applied") said.textContent = told || refusalText(answer);
      else {
        said.textContent = told || "";
        open = "";
        follow(before, TRIES);
      }
    } catch (error) {
      said.textContent = error.status ? notSent(error) : t("flow.gone");
    } finally {
      busy = false;
      draw();
    }
  }

  // The PC publishes the changed lists a moment later; a run that goes on is followed to its end.
  function follow(before, left) {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (!node.isConnected) return;
      await Promise.all([NAME, "picture_loras"].map((name) => refreshSection(name, 0))).catch(() => {});
      const same = section(NAME)?.revision === before;
      if (body()?.running) follow(null, TRIES);
      else if (same && left > 1) follow(before, left - 1);
    }, AGAIN_MS);
  }

  function editor(lora) {
    const choice = el("select", { "aria-label": `Model of ${lora.name}`, hook: "loralabels.family" }, [
      el("option", { value: "", text: "Choose a model" }),
      ...body().families.map((family) => el("option", { value: family.id, text: family.name })),
    ]);
    choice.value = lora.family || "";
    const save = el("button", { type: "button", class: "primary", text: "Save", hook: "loralabels.save", onclick: () => ask({ act: "set", lora: lora.id, family: choice.value }) });
    const ready = () => (save.disabled = busy || !choice.value);
    choice.addEventListener("change", ready);
    ready();
    const guess = body().families.find((family) => family.id === lora.suggestion);
    const agree = guess && el("button", { type: "button", text: `Yes, it is for ${guess.name}`, hook: "loralabels.agree", onclick: () => ask({ act: "set", lora: lora.id, family: guess.id }) });
    if (agree) agree.disabled = busy;
    return el("div", { class: "lora-label-edit", hook: "loralabels.editor" }, [
      guess ? el("p", { text: `The file looks made for ${guess.name}: ${lora.why}.`, hook: "loralabels.suggestion" }) : null,
      agree || null,
      withInfo(choice, "image.lora_labels"),
      save,
    ]);
  }

  const row = (lora) => {
    const chosen = open === lora.id;
    const name = el("button", { type: "button", "aria-expanded": String(chosen), hook: "loralabels.lora", onclick: () => {
      open = chosen ? "" : lora.id;
      draw();
    } }, [el("span", { text: lora.name }), el("small", { class: "muted", text: lora.missing ? "No label yet" : lora.label, hook: "loralabels.label" })]);
    return el("div", { class: "lora-label" }, [name, chosen ? editor(lora) : null]);
  };

  function draw() {
    const now = body();
    node.hidden = !now;
    if (!now) return;
    const missing = now.loras.filter((lora) => lora.missing);
    title.textContent = missing.length ? `No label yet: ${plural(missing.length, "LoRA")}` : "LoRA labels";
    about.textContent = now.about;
    run.textContent = now.running ? "Stop" : "Look up new LoRAs";
    run.disabled = busy;
    status.textContent = now.running && now.total ? `${now.text} ${now.done} of ${now.total}.` : now.text;
    const wanted = find.value.trim().toLowerCase();
    const found = now.loras.filter((lora) => lora.name.toLowerCase().includes(wanted));
    const drawn = found.slice(0, SHOWN);
    const part = (heading, loras) => (loras.length ? [el("h3", { text: heading }), ...loras.map(row)] : []);
    list.replaceChildren(...part("No label yet", drawn.filter((lora) => lora.missing)), ...part("Labelled", drawn.filter((lora) => !lora.missing)));
    more.textContent = [
      found.length ? "" : "No LoRA has that name.",
      found.length > SHOWN ? `${found.length - SHOWN} more: type part of a name.` : "",
      now.not_listed ? `${now.not_listed} more are shown on the PC only.` : "",
    ].filter(Boolean).join(" ");
  }

  const changed = (name) => {
    if (!node.isConnected) return bus.off("catalog:changed", changed);
    // A list drawn again would close the choice under the thumb.
    if (name === NAME && !list.contains(document.activeElement?.closest("select"))) draw();
  };
  bus.on("catalog:changed", changed);
  find.addEventListener("input", draw);
  find.addEventListener("keydown", (event) => event.key === "Enter" && event.preventDefault());
  draw();
  refreshSection(NAME)
    .then(() => {
      draw();
      if (body()?.running) follow(null, TRIES);
    })
    .catch(() => {}); // an older gateway has none
  return node;
}
