// FARM-PHONE-WORKER-CHOICE: which computer makes a pack run, in its check step. The PC says whether there is a choice at all
// (its "worker_choice" section) and, for this run, whether the Mac can take it and why not (``result.run_pack.worker``).
// The phone knows no rule of its own.

import { section } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { withInfo } from "../../core/helpinfo.js";
import { t } from "../../core/labels.js";

// An older PC, or one with its Mac route switched off, offers nothing, and then nothing is sent either.
export const workerOffered = () => section("worker_choice")?.body?.offered === true;

// ``said``: the PC's {chosen, mac, why}, or null while the PC is away: then it decides when it is back. ``pick(worker)`` is
// called for the other computer only.
export function workerChoice(said, chosen, pick) {
  const choice = (worker, off = false) =>
    el("button", {
      type: "button",
      text: t(`create.worker.${worker}`),
      hook: `create.worker-${worker}`,
      "aria-pressed": String(worker === chosen),
      ...(off ? { disabled: "" } : {}),
      onclick: () => worker !== chosen && pick(worker),
    });
  const note = said ? said.why : chosen === "mac" ? t("create.worker.later") : "";
  return el("section", { hook: "create.worker" }, [
    withInfo(el("p", { text: t("create.worker.title") }), "queue.worker_choice"),
    el("div", { class: "tools" }, [choice("pc"), choice("mac", Boolean(said) && !said.mac)]),
    note ? el("p", { class: "muted", hook: "create.worker-why", text: note }) : null,
  ]);
}
