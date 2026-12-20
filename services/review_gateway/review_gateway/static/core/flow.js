// PHONE-UX-13: one request flow. Every request to the PC goes through the same steps under the same names: "Set up"
// (the feature's own screen), "Check with the PC" (what will run, how many jobs, any warnings), then one button named
// for the outcome. With the PC away the check is replaced by "Queue for later", one tap: the request waits in the
// outbox and the PC checks it when it is back (RG-160). Nothing is queued until the PC's receipt says so.

import { api, idempotencyKey } from "./api.js";
import { summaryView, waitFor } from "./ask.js";
import { describeSettings, remembered } from "./controls.js";
import { closeSheet, el, sheet, toast } from "./dom.js";
import { t } from "./labels.js";
import { QUEUE_KEY, changeList, flush } from "./outbox.js";

// A PC that is there answers within seconds; after this long the phone offers not to wait for it.
const OFFER_AFTER_MS = 10000;

// What the button that leaves "Set up" says.
export const checkName = (away) => t(away ? "flow.later" : "flow.check");

// The button that ends the flow: "Queue", "Queue 12", or "Save" for a request that queues no job.
export function outcomeName({ job_count: jobs, queue_position: position }) {
  if (position === "none") return t("flow.save");
  return jobs > 1 ? t("flow.queue_n", { n: jobs }) : t("flow.queue");
}

// The steps by name, the one the owner is at (0, 1 or 2) marked.
export function stepLine(at, { away = false, outcome = t("flow.queue") } = {}) {
  const names = away ? [t("flow.setup"), t("flow.later")] : [t("flow.setup"), t("flow.check"), outcome];
  return el("ol", { class: "flow-steps", hook: "flow.steps", "aria-label": t("flow.steps") },
    names.map((name, index) => el("li", { text: name, ...(index === at ? { "aria-current": "step" } : {}) })),
  );
}

// The options in one line: what differs from the last request of this kind (``remember()`` keeps it when one is sent).
export function optionsLine(kind, descriptors, values) {
  const last = remembered(kind);
  const keys = [...new Set([...Object.keys(values), ...Object.keys(last)])].filter((key) => values[key] !== last[key]);
  if (!keys.length) return Object.keys(last).length ? t("flow.same") : "";
  const options = keys.map((key) => {
    if (Object.hasOwn(values, key)) {
      const said = describeSettings(descriptors, { [key]: values[key] });
      return said.length > 60 ? `${said.slice(0, 59)}…` : said;
    }
    return t("flow.left_out", { label: descriptors.settings.find((spec) => spec.key === key)?.label || key });
  });
  return t("flow.differs", { options: options.join(" · ") });
}

const button = (text, hook, onclick, primary = false) =>
  el("button", { type: "button", text, hook, onclick, ...(primary ? { class: "primary" } : {}) });
const actions = (...buttons) => el("div", { class: "sheet-actions" }, buttons);

// "Queue for later": ``request`` ({control, target} or {action, library_id, sha256}) waits in the outbox as a "queue"
// step; the PC compiles and admits it when it arrives, and shows any warnings then.
export function queueForLater(request, params) {
  const entry = { ...request, params: { step: "queue", ...params }, idempotency_key: idempotencyKey() };
  changeList(QUEUE_KEY, (list) => [...list, entry]);
  flush();
  closeSheet();
  toast(t("flow.kept"));
}

// Steps 2 and 3. ``send(params)`` sends the request and gives {record_id}; ``params`` is what was set up;
// ``done(summary, receipt)`` gives {title, text} once the PC has admitted it; ``refused(answer)`` shows why it cannot
// be, where the request was set up; ``later()`` keeps it for the PC (none: it cannot wait); ``back()`` returns to
// "Set up"; ``outcome(summary)`` names the last button.
export async function checkWithPc({ title, send, params, done, refused, later, back = closeSheet, outcome = outcomeName }) {
  const say = (heading, at, text, ...buttons) =>
    sheet(
      el("h2", { text: heading }),
      at ? stepLine(at) : null,
      el("p", { class: "muted", text }),
      actions(...buttons, button(t("flow.close"), "flow.close", closeSheet, !buttons.length)),
    );
  // ``sent``: the check that is still out; it is withdrawn first, and a check admits nothing.
  const keep = (sent) => {
    const leave = async () => {
      if (sent) await api(`/api/actions/${sent}/cancel`, {}).catch(() => null);
      later();
    };
    return later ? [button(t("flow.later"), "flow.later", leave, true)] : [];
  };

  const exchange = async (body, at, waiting) => {
    const node = say(title, at, waiting);
    const alive = () => document.getElementById("sheet") === node;
    try {
      const { record_id: recordId } = await send(body);
      if (body.step === "prepare" && later) {
        setTimeout(() => {
          if (alive()) node.querySelector(".sheet-actions").prepend(...keep(recordId));
        }, OFFER_AFTER_MS);
      }
      const answer = await waitFor(recordId, alive);
      if (answer) answered(recordId, answer, body.step);
    } catch (error) {
      if (!alive()) return;
      if (!error.status && body.step === "prepare") return say(title, at, t("flow.unreachable"), ...keep());
      const text = error.status === 429 ? t("flow.busy") : t("flow.not_sent", { code: error.code || t("flow.no_connection") });
      say(title, at, text, button(t("flow.back"), "flow.back", back));
    }
  };

  const answered = (recordId, answer, asked) => {
    // A confirm nobody answered may still be admitted: it is never offered again as a second request.
    if (answer.state === "pending") return say(title, 1, t("flow.silent"), ...(asked === "prepare" ? keep(recordId) : []));
    const summary = answer.receipt?.action_summary;
    if (asked === "confirm" && answer.state === "applied") {
      const said = done(summary, answer.receipt);
      return say(said.title, 0, said.text);
    }
    if (answer.state !== "applied" && !(answer.reason_code === "summary_changed" && summary)) return refused(answer);
    const name = outcome(summary);
    const confirm = (event) => {
      event.currentTarget.disabled = true;
      exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }, 2, t("flow.sending"));
    };
    return sheet(
      stepLine(1, { outcome: name }),
      answer.state === "applied" ? null : el("p", { class: "error", text: t("flow.changed") }),
      ...summaryView(summary),
      actions(button(t("flow.back"), "flow.back", back), button(name, "flow.go", confirm, true)),
    );
  };

  await exchange({ step: "prepare", ...params }, 1, t("flow.asking"));
}
