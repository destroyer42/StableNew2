// Asking the PC for a Learning test, through the one request flow (core/flow.js). The PC freezes the test with Learning's
// own Preview and admits it through Learning. With the PC away the request can wait in the outbox (RG-160).

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { checkWithPc, queueForLater } from "../../core/flow.js";

const GONE = "That picture is no longer in the PC's output folder (it was deleted or moved). Pick another picture.";

// request: {control, target, params}; ``back(text)`` shows the form again with why it was not possible.
export function askTest(title, request, back) {
  const { control, target, params } = request;
  return checkWithPc({
    title,
    params,
    send: (body) => sendRequest({ control, target, params: body, idempotency_key: idempotencyKey() }),
    later: () => queueForLater({ control, target }, params),
    back: () => back(),
    refused: (answer) => {
      const gone = answer.reason_code === "unknown_item" && target?.item;
      back(`Not possible: ${gone ? GONE : refusalText(answer)}`);
    },
    done: (_, receipt) => {
      const jobs = (receipt.job_ids || []).length;
      return {
        title: `${title}: queued`,
        text: `${jobs} job${jobs === 1 ? "" : "s"} admitted on the PC. When they are done, rate the pictures blind in Rate.`,
      };
    },
  });
}
