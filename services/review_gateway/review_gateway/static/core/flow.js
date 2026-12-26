// PHONE-UX-13: one request flow. Every request to the PC goes through the same steps under the same names: "Set up"
// (the feature's own screen), "Check with the PC" (what will run, how many jobs, any warnings), then one button named
// for the outcome. With the PC away the check is replaced by "Queue for later", one tap: the request waits in the
// outbox and the PC checks it when it is back (RG-160). Nothing is queued until the PC's receipt says so.

import { api, idempotencyKey } from "./api.js";
import { bus } from "./bus.js";
import { pcAway, sendRequest, summaryView, waitFor } from "./ask.js";
import { refusalText } from "./catalog.js";
import { describeSettings, remembered } from "./controls.js";
import { closeSheet, el, sheet, toast } from "./dom.js";
import { dropItemDrafts } from "./drafts.js";
import { t } from "./labels.js";
import { QUEUE_KEY, changeList, flush } from "./outbox.js";

// A PC that is there answers within seconds; after this long the phone offers not to wait for it.
export const OFFER_AFTER_MS = 10000;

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

// The buttons every screen of the flow has, for the ones that draw their own: "Check with the PC" leaves "Set up", ``goButton``
// ends the flow under the name of its outcome.
export const checkButton = (onclick, away = false) => button(checkName(away), "flow.check", onclick, true);
export const goButton = (name, onclick) => button(name, "flow.go", onclick, true);
export const laterButton = (onclick) => button(t("flow.later"), "flow.later", onclick, true);
export const backButton = (onclick) => button(t("flow.back"), "flow.back", onclick);

// Why a request did not leave the phone.
export const notSent = (error) =>
  error.status === 429 ? t("flow.busy") : t("flow.not_sent", { code: error.code || t("flow.no_connection") });

// Why a confirm the PC answered queued nothing.
export const notQueued = (answer) =>
  answer.reason_code === "summary_changed" ? t("flow.changed") : t("flow.not_queued", { reason: refusalText(answer) });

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
// ``done(summary, receipt)`` gives {title, text, buttons?} once the PC has admitted it; ``refused(answer)`` shows why it
// cannot be, where the request was set up; ``later()`` keeps it for the PC (none: it cannot wait); ``back()`` returns to
// "Set up"; ``outcome(summary)`` names the last button; ``view(summary, receipt)`` is what is read before it.
// ``probe`` asks first whether the PC is there; ``slow`` says what a check that takes the PC a while is doing (then
// waiting is not offered early); ``warn()`` is what must be read before "Queue for later"; ``lost()`` may take over,
// answering true, when the PC cannot be reached. ``admitted`` ({items, action}) is announced on the bus once, when the
// PC has admitted the request (Create > Recent lists it). Such a request's "Queue" is followed to its answer even when
// the sheet is closed (nothing is drawn then), and "flow:waiting" says it is out, or why nothing was queued.
// ``request`` ({control, target} or {action, library_id, sha256}) may stand for ``send``: the flow then makes the key,
// and "flow:waiting" carries what was sent until the gateway has answered, so it can be looked up or sent again.
export async function checkWithPc({
  title, send, params, admitted, done, refused, later, back = closeSheet, outcome = outcomeName, view = summaryView,
  probe = false, slow = "", warn = () => [], lost = () => false, request = null,
}) {
  const say = (heading, at, text, buttons = [], notes = []) =>
    sheet(
      el("h2", { text: heading }),
      at ? stepLine(at) : null,
      el("p", { class: "muted", text }),
      ...notes,
      actions(...buttons, button(t("flow.close"), "flow.close", closeSheet, !buttons.length)),
    );
  const goBack = () => backButton(() => back());
  // ``sent``: the check that is still out; it is withdrawn first, and a check admits nothing.
  const keep = (sent) => {
    let left = false; // a second tap while the check is being withdrawn must not queue the request twice
    const leave = async () => {
      if (left) return;
      left = true;
      if (sent) await api(`/api/actions/${sent}/cancel`, {}).catch(() => null);
      later();
    };
    return laterButton(leave);
  };
  const wait = (text, sent) => (later ? say(title, 1, text, [keep(sent), goBack()], warn()) : say(title, 1, text, [goBack()]));

  const exchange = async (body, at, waiting) => {
    const node = say(title, at, waiting);
    const alive = () => document.getElementById("sheet") === node;
    const followed = body.step === "confirm" && admitted;
    let out = request && { ...request, params: body, idempotency_key: idempotencyKey() };
    const tell = (more) => followed && bus.emit("flow:waiting", { ...admitted, ...(out && { request: out }), ...more });
    tell({});
    try {
      const { record_id: recordId } = await (out ? sendRequest(out) : send(body));
      out = null;
      tell({ record: recordId });
      if (body.step === "prepare" && later && !slow) {
        setTimeout(() => {
          if (alive()) node.querySelector(".sheet-actions").prepend(keep(recordId));
        }, OFFER_AFTER_MS);
      }
      const answer = await waitFor(recordId, followed ? () => true : alive);
      if (answer) answered(recordId, answer, body.step, alive());
    } catch (error) {
      // A confirm whose answer was lost may have arrived: it is not offered again as a second request.
      const unsure = !error.status && body.step === "confirm";
      if (error.status) out = null; // the gateway answered: there is nothing to look up
      tell({ reason: unsure ? t("flow.maybe_sent") : notSent(error) });
      if (!alive()) return;
      if (unsure) return say(title, at, t("flow.maybe_sent"));
      if (!error.status && body.step === "prepare") return lost() || wait(t(later ? "flow.unreachable" : "flow.gone"));
      say(title, at, notSent(error), [goBack()]);
    }
  };

  // ``open``: the sheet that waited is still the one on screen.
  const answered = (recordId, answer, asked, open) => {
    if (asked === "confirm" && answer.state === "applied" && admitted) bus.emit("flow:admitted", admitted);
    else if (asked === "confirm" && answer.state !== "pending" && admitted) {
      bus.emit("flow:waiting", { ...admitted, reason: notQueued(answer) });
    }
    if (!open) return;
    // A confirm nobody answered may still be admitted: it is never offered again as a second request.
    if (answer.state === "pending") return asked === "prepare" ? wait(t("flow.silent"), recordId) : say(title, 2, t("flow.silent"));
    const summary = answer.receipt?.action_summary;
    if (asked === "confirm" && answer.state === "applied") {
      const said = done(summary, answer.receipt);
      return say(said.title, 0, said.text, (said.buttons || []).filter(Boolean));
    }
    if (answer.reason_code === "unknown_item") (admitted?.items || (request?.library_id ? [request] : [])).forEach(dropItemDrafts);
    if (!summary || (answer.state !== "applied" && answer.reason_code !== "summary_changed")) return refused(answer);
    const name = outcome(summary);
    const confirm = (event) => {
      event.currentTarget.disabled = true;
      exchange({ step: "confirm", prepared_record: recordId, summary_revision: summary.revision }, 2, t("flow.sending"));
    };
    return sheet(
      stepLine(1, { outcome: name }),
      answer.state === "applied" ? null : el("p", { class: "error", text: t("flow.changed") }),
      ...view(summary, answer.receipt),
      actions(goBack(), goButton(name, confirm)),
    );
  };

  if (probe && later) {
    const node = say(title, 1, t("flow.looking"));
    const away = await pcAway();
    if (document.getElementById("sheet") !== node) return;
    if (away) return wait(t("flow.away"));
  }
  await exchange({ step: "prepare", ...params }, 1, slow || t("flow.asking"));
}
