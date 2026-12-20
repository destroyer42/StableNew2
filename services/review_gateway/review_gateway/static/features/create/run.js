// Asking the PC to run a pack, through the one request flow (core/flow.js): the PC's summary holds the jobs, the
// checkpoint, every changed setting and edited row. Here is only what a pack run says in its own words.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet } from "../../core/dom.js";
import { checkWithPc, queueForLater } from "../../core/flow.js";
import { notePack } from "./recent.js";

const CONTROL = "run_pack";
// One phone admission takes at most this many jobs (src/app/site_phone_queue.py MAX_PHONE_JOBS).
export const MAX_JOBS = 250;
// What these refusals mean for a pack run, where the shared wording is about a picture.
const PACK_DETAILS = {
  source_changed: "The pack changed on the PC. Open it again to see its rows as they are now.",
  choice_unavailable: "The PC does not offer this pack or one of these rows now.",
  operation_unsupported: "txt2img is switched off on the PC, so the PC cannot run a pack now.",
  size_unsupported: `The run is too large: the PC takes at most ${MAX_JOBS} jobs at once, and 64 variations in a row. Pick fewer rows, variations or runs.`,
  prompt_required: "A row's prompt is empty.",
};

const requestOf = (pack) => ({ control: CONTROL, target: { pack: pack.id, digest: pack.digest } });

export function queueLater(pack, params) {
  notePack(pack, params);
  queueForLater(requestOf(pack), params);
}

function refusal(answer) {
  const code = answer.receipt && answer.receipt.detail;
  return `Not possible: ${PACK_DETAILS[code] || refusalText({ ...answer, control: CONTROL })}`;
}

// ``say(text)`` shows the pack screen's error line.
export async function askRun(pack, params, say) {
  const title = `Run ${pack.label}`;
  say("");
  await checkWithPc({
    title,
    params,
    send: (body) => sendRequest({ ...requestOf(pack), params: body, idempotency_key: idempotencyKey() }),
    later: () => queueLater(pack, params),
    refused: (answer) => {
      closeSheet();
      say(refusal(answer));
    },
    done: (summary, receipt) => {
      notePack(pack, params);
      const jobs = summary?.job_count || (receipt.job_ids || []).length;
      return {
        title: `${title}: queued`,
        text: `${jobs} job${jobs === 1 ? "" : "s"} admitted on the PC. The pictures appear in the inbox as they finish.`,
      };
    },
  });
}
