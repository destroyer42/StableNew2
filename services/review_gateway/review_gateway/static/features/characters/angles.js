// CTW-3: step 3 of the walkthrough, the angle pictures of one character, as the PC's Character Training tab shows them:
// the angles as a table and the buttons that the PC offers now. A button that makes pictures goes through "Check with
// the PC" exactly as it was shown, so an old one is refused and nothing is made twice.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText, section } from "../../core/catalog.js";
import { closeSheet, el } from "../../core/dom.js";
import { checkWithPc } from "../../core/flow.js";
import { withInfo } from "../../core/helpinfo.js";

export const ANGLES = "character_angles";
export const MAKE_ANGLES = "make_angles"; // the walkthrough's next action
const COLUMNS = [
  ["label", "Angle"],
  ["made", "Made"],
  ["kept", "Kept"],
  ["rejected", "Rejected"],
];

const HELP = { make: "characters.angles.make", more: "characters.angles.more" };

const body = () => section(ANGLES)?.body || null;
const muted = (text) => el("p", { class: "muted", text });

// What the PC sent about this character's angles; null from an older PC or gateway, and when it did not fit.
export const anglesOf = (id) => body()?.characters.find((one) => one.id === id) || null;

export function openSitting(task, handlers) {
  handlers.close();
  location.hash = task ? `#/rate/${task}` : "#/rate";
}

function table(lines) {
  if (!lines.length) return null;
  return el("div", { class: "character-table" }, [
    el("table", { hook: "characters.angles.table" }, [
      el("thead", {}, [el("tr", {}, COLUMNS.map(([, text]) => el("th", { scope: "col", text })))]),
      el("tbody", {}, lines.map((line) => el("tr", {}, COLUMNS.map(([key]) => el("td", { text: String(line[key]) }))))),
    ]),
  ]);
}

function send(one, run, { act, rows, angle, editor }, handlers) {
  const back = (message = "") => {
    closeSheet();
    handlers.again(message);
  };
  handlers.close();
  checkWithPc({
    title: one.name,
    params: { character: one.id, act, run, rows, angle, editor },
    send: (params) => sendRequest({ control: ANGLES, target: {}, params, idempotency_key: idempotencyKey() }),
    back,
    refused: (answer) => back(refusalText(answer)),
    done: () => {
      handlers.changed();
      return {
        title: one.name,
        text: "The pictures are in the queue. They come to To Rate when they are done.",
        buttons: [el("button", { type: "button", hook: "characters.again", text: "Back to the character", onclick: () => back() })],
      };
    },
  });
}

export function anglesNodes(one, handlers) {
  if (body()?.left_out.includes(one.id)) return [muted("This list is too long to show here. Look at it on the PC.")];
  const view = anglesOf(one.id);
  if (!view) return [];
  const press = (action) => {
    if (action.act === "reference") return handlers.open(2);
    if (action.act === "rate") return openSitting(view.task, handlers);
    return send(one, view.run, action, handlers);
  };
  return [
    withInfo(el("h3", { text: "Angle pictures" }), "characters.angles"),
    ...view.lines.map(muted),
    table(view.table),
    ...view.actions.flatMap((action, index) => [
      withInfo(el("button", {
        type: "button",
        class: index ? "wide" : "wide primary",
        hook: `characters.angles.${action.act}${action.angle ? `.${action.angle}` : ""}`,
        text: action.label,
        onclick: () => press(action),
      }), HELP[action.act]),
      muted(action.text),
    ]),
  ];
}
