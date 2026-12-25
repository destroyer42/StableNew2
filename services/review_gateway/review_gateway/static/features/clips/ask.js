// Asking the PC for a clip, through the one request flow (core/flow.js): the check, then Queue.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { actionLabel, refusalText } from "../../core/catalog.js";
import { checkWithPc, queueForLater } from "../../core/flow.js";

// What a form needs to say about a refusal: why.
export function refusal(answer, text = `Not possible: ${refusalText(answer)}`) {
  return { text };
}

// The PC refuses these as a request that waits for it: a continuation reads the clip from its disk.
const CANNOT_WAIT = new Set(["continue_clip"]);

// ``back(refusal)`` shows the form again; a refusal carries {text} for it. When the PC cannot be reached the form's own
// request can be left waiting for it ("Queue for later"), or "Back" returns to the form as it was filled in.
export function askClip(item, action, params, back) {
  const label = actionLabel(action);
  const request = { action, library_id: item.library_id, sha256: item.sha256 };
  return checkWithPc({
    title: label,
    params,
    admitted: { items: [item], action },
    send: (body) =>
      sendRequest({ library_id: item.library_id, sha256: item.sha256, action, params: body, idempotency_key: idempotencyKey() }),
    back: () => back(),
    refused: (answer) => back(refusal(answer)),
    later: CANNOT_WAIT.has(action) ? undefined : () => queueForLater(request, params),
    done: (_, receipt) => {
      const jobs = (receipt.job_ids || []).length;
      return {
        title: `${label}: queued`,
        text:
          jobs > 1
            ? `${jobs} clips admitted on the PC. They arrive as one group.`
            : "1 job admitted on the PC. The clip appears in the inbox once it is published.",
      };
    },
  });
}
