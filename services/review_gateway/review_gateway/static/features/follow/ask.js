// Asking the PC to follow a movement, through the one request flow (core/flow.js; design 5.1). The PC prepares the movement
// (a minute or so of CPU: unmeasured), lines it up when asked, and shows exactly what it would queue. With the PC away the
// request waits on the phone (RG-160) and "Queue for later" is the same one tap, under the engine's own warnings.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { followRefusal, refusalText, warningBlock } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { backButton, checkWithPc, queueForLater } from "../../core/flow.js";
import { ACTION, engine } from "./model.js";

const LABEL = "Follow a movement";
const AWAY = "Queue for later is your one tap for the experimental engine.";

// ``item``: the start picture or clip; ``params``: {settings, variants?}; ``back()`` shows the screen again; ``scene``: a
// setting picture was chosen, so the one job admitted is the new picture and its clip follows by itself.
export function askFollow(item, params, back, scene = false) {
  const request = { action: ACTION, library_id: item.library_id, sha256: item.sha256 };
  return checkWithPc({
    title: LABEL,
    params,
    slow: "The PC is preparing the movement…",
    send: (body) => sendRequest({ ...request, params: body, idempotency_key: idempotencyKey() }),
    later: () => queueForLater(request, params),
    warn: () => [...(engine()?.warnings || []).map((title) => warningBlock({ title })), el("p", { class: "muted", text: AWAY })],
    back: () => back(),
    refused: (answer) => refused(item, params, back, answer, scene),
    done: (_, receipt) => {
      if (scene) return { title: LABEL, text: "The new picture is admitted on the PC. Its clip is queued by itself when the picture is ready." };
      const jobs = (receipt.job_ids || []).length;
      return {
        title: LABEL,
        text: jobs > 1 ? `${jobs} clips admitted on the PC. They arrive as one group.` : "1 job admitted on the PC. The clip appears in the inbox once it is published.",
      };
    },
  });
}

function refused(item, params, back, answer, scene) {
  // A fit that cannot be done never runs unaligned unasked; the owner may ask for that (OD-M7).
  const unlined = answer.receipt?.result?.[ACTION]?.code === "fit_failed";
  sheet(
    el("h2", { text: LABEL }),
    el("p", { class: "muted", text: followRefusal(answer) || `Not possible: ${refusalText(answer)}` }),
    el("div", { class: "sheet-actions" }, [
      backButton(() => back()),
      unlined ? el("button", { type: "button", text: "Queue without lining up", onclick: () => askFollow(item, withoutFit(params), back, scene) }) : null,
      el("button", { type: "button", text: "Close", onclick: closeSheet }),
    ]),
  );
}

// The same request, lined up by nobody: one clip, whatever was varied in the line-up.
function withoutFit(params) {
  const { variants, settings } = params;
  const kept = variants?.key === "align" ? { settings } : params;
  return { ...kept, settings: { ...kept.settings, align: "none" } };
}
