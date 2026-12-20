// REFPACK-POSE-SET: the picker sheet. Tick body poses and head angles, "Make on the PC" asks for the PC's summary,
// Confirm draws them. Everything listed is the PC's "pose_set" section; the PC checks every id and draws through the
// same code as its own "Make pose set" dialog, so a choice made here makes the same files as the same choice there.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView, waitFor } from "../../core/ask.js";
import { refreshSection, refusalText, section } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";

const NAME = "pose_set";
const set = () => section(NAME)?.body || null;
const button = (text, onclick, primary, hook) => el("button", { type: "button", class: primary ? "primary" : "", text, onclick, ...(hook ? { hook } : {}) });
const picture = (body, angle) => `${body}_${angle}`;

// How many of the set's pictures the PC's library holds at the default size.
export function madeCount(found) {
  const have = new Set(found.in_library);
  return found.bodies.reduce((count, one) => count + found.angles.filter((angle) => have.has(picture(one.id, angle.id))).length, 0);
}

const say = (title, text, ...actions) =>
  sheet(el("h2", { text: title }), el("p", { class: "muted", text }), el("div", { class: "sheet-actions" }, [...actions, button("Close", closeSheet)]));

// ``params``: {bodies, angles} to send; ``step`` prepare then confirm. Nothing is queued, so no waiting for an away PC.
async function exchange(params, waiting) {
  const node = say("OpenPose poses", waiting);
  const alive = () => document.getElementById("sheet") === node;
  try {
    const { record_id: recordId } = await sendRequest({ control: "pose_set", target: {}, params, idempotency_key: idempotencyKey() });
    const answer = await waitFor(recordId, alive);
    if (!answer) return;
    if (answer.state === "pending") return say("OpenPose poses", "The PC has not answered. It may be off.");
    answered(recordId, answer, params);
  } catch (error) {
    if (alive()) say("OpenPose poses", error.status ? `Not sent: ${error.code || "no connection"}.` : "The PC cannot be reached now.");
  }
}

// A confirm names only its prepare (the PC keeps what was asked): no ids are repeated.
function answered(recordId, answer, params) {
  const summary = answer.receipt?.action_summary;
  if (answer.state === "applied" && params.step === "confirm") {
    const result = answer.receipt?.result?.pose_set || {};
    void refreshSection(NAME, 0);
    return say("OpenPose poses: done", `${result.written ?? 0} new, ${result.present ?? 0} already there, ${result.rewritten ?? 0} redrawn.`);
  }
  if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) {
    void refreshSection(NAME, 0);
    const why = answer.receipt?.result?.pose_set?.code === "no_library" ? "The PC has no OpenPose library set up yet." : refusalText(answer);
    return say("OpenPose poses", `Not done. ${why}`);
  }
  return sheet(
    answer.state === "applied" ? null : el("p", { class: "error", text: "The PC's summary changed. Check it again." }),
    ...summaryView(summary),
    el("div", { class: "sheet-actions" }, [
      button("Back", closeSheet),
      button(
        "Confirm",
        (event) => {
          event.currentTarget.disabled = true;
          void exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }, "Drawing on the PC…");
        },
        true,
        "poseset.confirm",
      ),
    ]),
  );
}

function ticks(heading, list, chosen) {
  return [
    el("p", { class: "setting-name", text: heading }),
    el(
      "div",
      { class: "poseset-ticks" },
      list.map((one) => {
        const box = el("input", { type: "checkbox", "aria-label": one.label, hook: `poseset.${one.id}` });
        box.checked = chosen.has(one.id);
        box.addEventListener("change", () => (box.checked ? chosen.add(one.id) : chosen.delete(one.id)));
        return el("label", {}, [box, el("span", { text: one.label })]);
      }),
    ),
  ];
}

export function openPicker() {
  const found = set();
  if (!found) return;
  const bodies = new Set(found.bodies.map((one) => one.id));
  const angles = new Set(found.angles.map((one) => one.id));
  const have = new Set(found.in_library);
  const note = el("p", { class: "muted", hook: "poseset.note" });
  const redraw = () => {
    const wanted = found.bodies.flatMap((one) => found.angles.filter((a) => bodies.has(one.id) && angles.has(a.id)).map((a) => picture(one.id, a.id)));
    const there = wanted.filter((id) => have.has(id)).length;
    note.textContent = `${wanted.length} chosen, ${there} already made on the PC.`;
    make.disabled = wanted.length === 0;
  };
  const make = button(
    "Make on the PC",
    () => exchange({ step: "prepare", bodies: [...bodies], angles: [...angles] }, "Asking the PC for a summary…"),
    true,
    "poseset.make",
  );
  const node = sheet(
    el("h2", { text: "OpenPose poses" }),
    el("p", { class: "muted", text: `${madeCount(found)} of ${found.bodies.length * found.angles.length} made on the PC.` }),
    ...ticks("Body poses", found.bodies, bodies),
    ...ticks("Head angles", found.angles, angles),
    note,
    el("div", { class: "sheet-actions" }, [make, button("Close", closeSheet)]),
  );
  node.addEventListener("change", redraw);
  redraw();
}
