// NIGHTLY-RUN-PHONE: the nightly check's part of the Queue tab, and the sheet that chooses its models. Everything from
// the server is put on screen as text.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { refreshSection, refusalText, section } from "../../core/catalog.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { notSent } from "../../core/flow.js";
import { withInfo } from "../../core/helpinfo.js";
import { t } from "../../core/labels.js";

const NAME = "nightly_check";
const HELP = "queue.nightly_check";
const AGAIN_MS = 3000;
const TRIES = 8; // how often the section is read again after a change, until it shows it

// The PC publishes what changed a moment later.
function follow(before, left = TRIES) {
  setTimeout(async () => {
    await refreshSection(NAME, 0).catch(() => {});
    if (section(NAME)?.revision === before && left > 1) follow(before, left - 1);
  }, AGAIN_MS);
}

// One change, in one step; gives the words to say about it.
async function change(params, alive) {
  const before = section(NAME)?.revision;
  try {
    const { record_id: recordId } = await sendRequest({ control: NAME, target: {}, params: { step: "queue", ...params }, idempotency_key: idempotencyKey() });
    const answer = await waitFor(recordId, alive);
    if (!answer) return "";
    const told = answer.receipt?.result?.[NAME]?.text;
    if (answer.state === "pending") return t("flow.silent");
    if (answer.state !== "applied") return told || refusalText(answer);
    follow(before);
    return told || "";
  } catch (error) {
    return error.status ? notSent(error) : t("flow.gone");
  }
}

function field(entry, automatic) {
  const said = el("p", { class: "muted", role: "status", hook: "nightly.said" });
  const choice = el("select", { "aria-label": entry.label, hook: `nightly.name-${entry.key}` }, [
    el("option", { value: "", text: automatic }),
    ...entry.choices.map((one) => el("option", { value: one.id, text: one.name })),
    entry.missing ? el("option", { value: entry.chosen, text: t("queue.nightly.not_installed", { name: entry.missing }) }) : null,
  ]);
  choice.value = entry.chosen;
  let kept = entry.chosen;
  choice.addEventListener("change", async () => {
    choice.disabled = true;
    said.textContent = t("flow.sending");
    const wanted = choice.value;
    said.textContent = await change({ act: "name", name: entry.key, choice: wanted }, () => choice.isConnected);
    if (said.textContent === t("queue.nightly.saved")) kept = wanted;
    else choice.value = kept;
    choice.disabled = false;
  });
  return el("div", { class: "setting" }, [el("span", { class: "setting-name", text: entry.label }), withInfo(choice, HELP), said]);
}

function chooseNames() {
  const body = section(NAME)?.body;
  if (!body) return;
  sheet(
    el("h2", { text: t("queue.nightly.names_title") }),
    el("p", { class: "muted", text: t("queue.nightly.names_note") }),
    ...body.names.map((entry) => field(entry, body.automatic)),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "nightly.close" })]),
  );
}

// The PC's line starts with the name the line above already says.
const lastRun = (line) => {
  const rest = line.replace(/^Nightly check: /, "");
  return rest.charAt(0).toUpperCase() + rest.slice(1);
};

export function rows() {
  const body = section(NAME)?.body;
  if (!body) return null;
  const toggle = el("button", {
    type: "button",
    hook: "nightly.switch",
    text: t(body.on ? "queue.nightly.turn_off" : "queue.nightly.turn_on"),
    onclick: async () => {
      toggle.disabled = true;
      const told = await change({ act: body.on ? "off" : "on" }, () => true);
      if (told) toast(told);
      toggle.disabled = false;
    },
  });
  return el("section", { class: "run", hook: "nightly.check" }, [
    withInfo(el("p", { hook: "nightly.state", text: t(body.on ? "queue.nightly.on" : "queue.nightly.off") }), HELP),
    el("p", { class: "muted", hook: "nightly.line", text: lastRun(body.line) }),
    ...body.failed.map((text) => el("p", { class: "error", hook: "nightly.failed", text })),
    el("div", { class: "tools" }, [toggle, el("button", { type: "button", hook: "nightly.names", text: t("queue.nightly.names"), onclick: chooseNames })]),
  ]);
}
