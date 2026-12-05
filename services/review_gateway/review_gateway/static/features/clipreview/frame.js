// CLIP-REVIEW CR-4 (REVIEW_GATEWAY section 47): the Frame sheet. A clip kept with Frame opens it: **Last frame** or **This
// frame** (the time the clip was paused at). The PC says which frame that is, whether it is the picture the job saved
// or is decoded from the video, and then keeps it as a new picture on the PC. The clip is not changed and nothing is
// queued. As Harvest, it is a summary first and then Save; with the PC away the request can wait on the phone.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { CONTROL, frameParams, frameRefusal, savedLines, thisFrameText } from "../../core/clipframe.js";
import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { QUEUE_KEY, changeList, flush } from "../../core/outbox.js";

const button = (text, onclick, className = "") => el("button", { type: "button", class: className, text, onclick });

// ``time`` is where the clip was paused, in seconds (NaN when the phone could not tell).
export function frameSheet({ item, time }) {
  const target = { item: { library_id: item.library_id, sha256: item.sha256 } };
  let picked = ""; // "last" | "at"
  let prepared = null; // {recordId, revision}: the PC's summary of the frame picked
  let turn = 0; // a choice made while an earlier one is still being asked about makes that one's answer stale
  const said = el("div", { class: "frame-said", "aria-live": "polite" });
  const last = button("Last frame", () => choose("last"));
  const here = button(thisFrameText(time), () => choose("at"));
  here.disabled = frameParams("at", time) === null;
  const save = button("Save picture", () => confirm(), "primary");
  const away = button("Save when the PC is back", () => later());
  save.disabled = true;
  away.hidden = true;
  const node = sheet(
    el("h2", { text: "Use a frame" }),
    el("p", { class: "muted", text: "Keep one picture from this clip. The clip is not changed." }),
    el("div", { class: "chips frame-choices", role: "group", "aria-label": "Which frame" }, [last, here]),
    said,
    el("div", { class: "sheet-actions frame-confirm" }, [button("Close", closeSheet), away, save]),
  );
  const alive = () => document.getElementById("sheet") === node;
  const say = (text, kind = "muted") => said.replaceChildren(el("p", { class: kind, text }));

  async function exchange(params) {
    const { record_id: recordId } = await sendRequest({ control: CONTROL, target, params, idempotency_key: idempotencyKey() });
    const answer = await waitFor(recordId, alive);
    return answer && { recordId, answer };
  }

  const notPossible = (answer) => {
    away.hidden = true; // asked again later it would be refused again
    save.disabled = true;
    say(frameRefusal(answer) || `Not possible: ${refusalText(answer)}`, "error");
  };

  const failed = (error) => {
    if (!alive()) return;
    save.disabled = !prepared; // what was summarised can be sent again
    away.hidden = Boolean(error.status);
    say(error.status ? `Not sent: ${error.code || "no connection"}.` : "The PC cannot be reached now.", "error");
  };

  const summarise = (summary, note) =>
    said.replaceChildren(...[note ? el("p", { class: "error", text: note }) : null, ...summary.lines.map((line) => el("p", { text: line }))].filter(Boolean));

  function choose(pick) {
    picked = pick;
    last.setAttribute("aria-pressed", String(pick === "last"));
    here.setAttribute("aria-pressed", String(pick === "at"));
    void prepare();
  }

  // The PC's summary of the frame picked: which frame, and where its picture comes from.
  async function prepare() {
    const mine = ++turn;
    prepared = null;
    save.disabled = true;
    away.hidden = false; // while the PC has not answered, the request can wait on the phone
    say("Asking the PC which frame that is…");
    try {
      const found = await exchange({ step: "prepare", ...frameParams(picked, time) });
      if (!found || !alive() || mine !== turn) return;
      const { recordId, answer } = found;
      const summary = answer.receipt?.action_summary;
      if (answer.state === "pending") return say("The PC has not answered. It may be off.", "error");
      if (answer.state !== "applied" || !summary) return notPossible(answer);
      prepared = { recordId, revision: summary.revision };
      away.hidden = true;
      save.disabled = false;
      summarise(summary);
    } catch (error) {
      if (mine === turn) failed(error);
    }
  }

  function showSaved(result) {
    const [what, ...rest] = savedLines(result);
    sheet(
      el("h2", { text: result.status === "existing" ? "Already kept" : "Frame kept" }),
      el("p", { text: what }),
      ...rest.map((line) => el("p", { class: "muted", text: line })),
      el("div", { class: "sheet-actions" }, [button("Done", closeSheet, "primary")]),
    );
  }

  async function confirm() {
    if (!prepared) return;
    const mine = ++turn;
    save.disabled = true;
    try {
      const kept = prepared;
      say("The PC is keeping the frame…");
      const found = await exchange({ step: "confirm", prepared_record: kept.recordId, summary_revision: kept.revision });
      if (!found || !alive() || mine !== turn) return;
      const { recordId, answer } = found;
      const summary = answer.receipt?.action_summary;
      if (answer.state === "applied") return showSaved(answer.receipt.result[CONTROL]);
      if (answer.state === "pending") {
        // A job is running: the PC takes the picture when it is done, and the answer is not waited for here.
        away.hidden = true;
        return say("Still working. The PC keeps the frame when no job is running.");
      }
      if (answer.reason_code === "summary_changed" && summary) {
        prepared = { recordId, revision: summary.revision };
        save.disabled = false;
        return summarise(summary, "The PC's summary changed. Check it again.");
      }
      prepared = null;
      notPossible(answer);
    } catch (error) {
      if (mine === turn) failed(error);
    }
  }

  // "queue": the PC checks and keeps it when the request arrives.
  function later() {
    const params = frameParams(picked, time);
    if (!params) return;
    changeList(QUEUE_KEY, (list) => [...list, { control: CONTROL, target, params: { step: "queue", ...params }, idempotency_key: idempotencyKey() }]);
    flush();
    toast("Saved; the PC keeps the frame when it is back");
    closeSheet();
  }
}
