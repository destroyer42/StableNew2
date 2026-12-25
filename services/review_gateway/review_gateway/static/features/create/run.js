// Asking the PC to run a pack, through the one request flow (core/flow.js): the PC's summary holds the jobs, the
// checkpoint, every changed setting and edited row. Here is only what a pack run says in its own words.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, summaryView } from "../../core/ask.js";
import { refusalText } from "../../core/catalog.js";
import { closeSheet } from "../../core/dom.js";
import { checkWithPc, queueForLater } from "../../core/flow.js";
import { notePack } from "./recent.js";
import { workerChoice, workerOffered } from "./worker.js";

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

// ``worker`` is left out of what Recent keeps: the next run is this PC's again.
function queueLater(pack, params, worker = {}) {
  notePack(pack, params);
  queueForLater(requestOf(pack), { ...params, ...worker });
}

function refusal(answer) {
  const code = answer.receipt && answer.receipt.detail;
  return `Not possible: ${PACK_DETAILS[code] || refusalText({ ...answer, control: CONTROL })}`;
}

// ``say(text)`` shows the pack screen's error line.
// ``away``: the PC was not there. The run is kept for later at once, or after the choice of the computer when there is one.
export async function askRun(pack, params, say, { away = false, chosen = "pc" } = {}) {
  if (away && !workerOffered()) return queueLater(pack, params);
  const title = `Run ${pack.label}`;
  let worker = workerOffered() ? { worker: chosen } : {};
  // While the PC is away nobody checks: the pick only changes what is kept.
  const unchecked = () => {
    const node = workerChoice(null, worker.worker, (next) => {
      worker = { worker: next };
      node.replaceWith(unchecked());
    });
    return node;
  };
  say("");
  await checkWithPc({
    title,
    params: { ...params, ...worker },
    probe: away,
    send: (body) => sendRequest({ ...requestOf(pack), params: body, idempotency_key: idempotencyKey() }),
    later: () => queueLater(pack, params, worker),
    warn: () => (worker.worker ? [unchecked()] : []),
    // Another computer is another request: the PC checks the run again for it.
    view: (summary, receipt) => {
      const said = receipt?.result?.[CONTROL]?.worker;
      const pick = (next) => askRun(pack, params, say, { chosen: next });
      return [...summaryView(summary), said ? workerChoice(said, said.chosen, pick) : null];
    },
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
