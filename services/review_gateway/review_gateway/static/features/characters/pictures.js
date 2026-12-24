// CHAR-TRAIN-3B1: the training pictures of one character, as the PC's Character Training tab shows them: the plan as a
// table, the next rows, what was not made and why, and the lists of a plan that has not started. Everything goes
// through "Check with the PC"; the rows sent are the ones shown, so an old list is refused and nothing is made twice.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText, section } from "../../core/catalog.js";
import { closeSheet, el } from "../../core/dom.js";
import { checkWithPc } from "../../core/flow.js";

export const PICTURES = "character_pictures";
export const PICTURE_SET = "character_set";
export const PICTURE_ACTIONS = ["plan_pictures", "make_pictures", "retry_pictures", "fill_pictures"];
const GAPS = [
  ["label", "Framing"],
  ["kept", "Kept"],
  ["wanted", "Wanted"],
  ["missing", "Missing"],
];
const COLUMNS = [
  ["label", "Framing"],
  ["planned", "Planned"],
  ["front", "Front"],
  ["three_quarter", "Three-quarter"],
  ["side", "Side"],
  ["made", "Made"],
  ["kept", "Kept"],
  ["rejected", "Rejected"],
];

const body = () => section(PICTURES)?.body || null;
const leftOut = (id) => Boolean(body()?.left_out.includes(id));

// What the PC sent about this character's pictures; null from an older PC or gateway, and when it did not fit.
export function viewOf(id) {
  if (!body() || leftOut(id)) return null;
  return body().characters.find((one) => one.id === id) || body().empty;
}
export const sittingOf = (id) => viewOf(id)?.task || "";

const muted = (text) => el("p", { class: "muted", text });
const press = (hook, text, onclick, primary = false) =>
  el("button", { type: "button", class: primary ? "wide primary" : "wide", hook: `characters.pictures.${hook}`, text, onclick });

function table(lines, columns = COLUMNS, hook = "table") {
  if (!lines.length) return null;
  return el("div", { class: "character-table" }, [
    el("table", { hook: `characters.pictures.${hook}` }, [
      el("thead", {}, [el("tr", {}, columns.map(([, text]) => el("th", { scope: "col", text })))]),
      el("tbody", {}, lines.map((line) => el("tr", {}, columns.map(([key]) => el("td", { text: String(line[key]) }))))),
    ]),
  ]);
}

// Rows to tick, and the button that switches the ticked ones.
function rowList(name, title, rows, text, send) {
  if (!rows.length) return null;
  const button = press(name, text, () => {
    const ids = [...node.querySelectorAll("input:checked")].map((input) => input.value);
    if (ids.length) send(ids);
  });
  const node = el("details", { hook: `characters.pictures.list.${name}` }, [
    el("summary", { text: `${title} · ${rows.length}` }),
    ...rows.map((row) =>
      el("label", { class: "character-row" }, [
        el("input", { type: "checkbox", value: row.id }),
        el("span", {}, [el("span", { text: row.text }), row.reason ? el("span", { class: "muted", text: row.reason }) : null]),
      ]),
    ),
    button,
  ]);
  return node;
}

// What the kept pictures lack, the button that makes it, and the training folder. Nothing from a PC that does not send it.
function setNodes(id, run, send) {
  const set = section(PICTURE_SET)?.body?.characters.find((one) => one.id === id && one.run === run);
  if (!set) return [];
  const rows = set.missing.map((row) => row.id);
  return [
    el("h3", { text: "The kept set" }),
    ...set.lines.map(muted),
    table(set.gaps, GAPS, "gaps"),
    set.missing_text ? muted(set.missing_text) : null,
    rows.length ? press("missing", `Make the missing ones (${rows.length})`, () => send("missing", { rows }), true) : null,
    el("h3", { text: "Training folder" }),
    set.export_text ? muted(set.export_text) : null,
    set.export ? press("export", "Make the training folder", () => send("export", {})) : null,
    ...set.exports.map((one) => el("p", { class: "muted", hook: `characters.pictures.export.${one.state}`, text: one.text })),
  ];
}

function lists(view, send) {
  const made = el(
    "select",
    { hook: "characters.pictures.made" },
    view.made_choices.map((n) => el("option", { value: String(n), text: String(n) })),
  );
  made.value = String(view.made);
  const area = (name) => {
    const node = el("textarea", { rows: "6", hook: `characters.pictures.${name}` });
    node.value = view[name].join("\n");
    return node;
  };
  const outfits = area("outfits");
  const settings = area("settings");
  const read = (node) => node.value.split("\n").map((line) => line.trim()).filter(Boolean);
  const plan = () => send("plan", { made: Number(made.value), outfits: read(outfits), places: read(settings) });
  return el("div", { class: "character-lists" }, [
    el("label", {}, [el("span", { text: "How many pictures to make (about half are kept)" }), made]),
    el("label", {}, [el("span", { text: "Outfits, one on each line" }), outfits]),
    el("label", {}, [el("span", { text: "Settings (places), one on each line" }), settings]),
    press("plan", view.run ? "Make the plan again" : "Make the picture plan", plan, !view.run),
  ]);
}

export function picturesNodes(one, handlers) {
  if (leftOut(one.id)) return [muted("This plan is too long to show here. Look at it on the PC.")];
  const view = viewOf(one.id);
  if (!view) return [];
  const send = (act, more) => {
    const back = (message = "") => {
      closeSheet();
      handlers.again(message);
    };
    handlers.close();
    checkWithPc({
      title: one.name,
      params: { character: one.id, act, run: view.run, ...more },
      send: (params) => sendRequest({ control: PICTURES, target: {}, params, idempotency_key: idempotencyKey() }),
      back,
      refused: (answer) => back(refusalText(answer)),
      done: () => {
        handlers.changed();
        const jobs = ["queue", "retry", "missing"].includes(act);
        return {
          title: one.name,
          text: jobs
            ? "The pictures are in the queue. They come to To Rate when they are done."
            : act === "export"
              ? "The PC makes the training folder now and checks it. Open this step again in a moment to see the result."
              : "Saved. Nothing is queued.",
          buttons: [
            el("button", { type: "button", hook: "characters.again", text: "Back to the character", onclick: () => back() }),
          ],
        };
      },
    });
  };
  const rows = (act) => (ids) => send(act, { rows: ids });
  const all = (list) => ({ rows: list.map((row) => row.id) });
  return [
    el("h3", { text: "Training pictures" }),
    ...view.lines.map(muted),
    table(view.table),
    view.next.length ? press("queue", `Make the next ${view.next.length}`, () => send("queue", all(view.next)), true) : null,
    rowList("off", "Next pictures", view.next, "Leave out the chosen rows", rows("off")),
    rowList("off_failed", "Not made", view.failed, "Leave out the chosen rows", rows("off")),
    view.failed.length ? press("retry", `Retry ${view.failed.length}`, () => send("retry", all(view.failed)), true) : null,
    rowList("on", "Left out", view.off, "Take the chosen rows back in", rows("on")),
    view.editable ? lists(view, send) : null,
    ...setNodes(one.id, view.run, send),
  ];
}
