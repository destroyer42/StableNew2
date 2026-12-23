// PHONE-UPLOAD: choose a file, how far it is, and what became of it. The same on the page and in a form.

import { uploadRefusal } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { button } from "../../core/kit/button.js";
import { t } from "../../core/labels.js";
import { cancel, follow, jobFor, send } from "./send.js";

const BUSY = ["reading", "sending", "offline"];

// ``use(item)`` is what "Use it" does; without it the button is not there.
export function uploadPanel(entry, use) {
  const { purpose } = entry;
  const job = jobFor(purpose);
  const hook = (name) => `upload.${name}-${purpose}`;
  const input = el("input", {
    type: "file",
    accept: purpose === "start_picture" ? "image/*" : entry.media_types.join(","),
    "aria-label": t(`upload.choose.${purpose}`),
    hook: hook("file"),
    onchange: () => {
      const [file] = input.files;
      input.value = ""; // the same file can be chosen again
      if (file) send(job, file);
    },
  });
  input.hidden = true;
  const choose = button({ text: t(`upload.choose.${purpose}`), hook: hook("choose"), onClick: () => input.click() });
  const again = button({ text: t("upload.retry"), hook: hook("retry"), onClick: () => send(job, job.file) });
  const stop = button({ text: t("upload.cancel"), kind: "quiet", hook: hook("cancel"), onClick: () => cancel(job) });
  const take = button({ text: t("upload.use"), kind: "primary", hook: hook("use"), onClick: () => use(job.item) });
  const bar = el("progress", { max: "1", "aria-label": t("upload.progress"), hook: hook("progress") });
  const line = el("p", { role: "status", hook: hook("status") });
  const node = el("div", { class: "upload-panel" }, [input, line, bar, el("div", { class: "upload-buttons" }, [choose, again, take, stop])]);
  const draw = () => {
    const { stage } = job;
    const part = job.total ? job.sent / job.total : 0;
    const words = stage === "failed" ? uploadRefusal(job.code) : stage === "idle" ? "" : t(`upload.stage.${stage}`, { percent: Math.floor(part * 100) });
    if (line.textContent !== words) line.textContent = words;
    line.className = stage === "failed" ? "error" : "muted";
    line.hidden = !words;
    bar.value = part;
    bar.hidden = !["sending", "offline"].includes(stage);
    choose.hidden = BUSY.includes(stage);
    again.hidden = stage !== "failed" || !job.file;
    stop.hidden = !["unfinished", "waiting", ...BUSY].includes(stage);
    take.hidden = stage !== "ready" || !use;
  };
  job.panels.push({ node, draw });
  draw();
  setTimeout(() => follow(job)); // once the panel is on the page
  return node;
}
