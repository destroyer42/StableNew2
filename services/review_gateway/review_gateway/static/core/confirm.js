// PHONE-UX-06: a yes-or-no question as a kit sheet, in place of the browser's own confirm box.

import { closeSheet, el } from "./dom.js";
import { t } from "./labels.js";
import { button } from "./kit/button.js";
import { openSheet } from "./kit/sheet.js";

// True only when the owner confirms. Cancel, Back, Escape, a tap outside and a move to another screen are all "no".
export function confirmSheet({ title, text, confirm, kind = "primary", hook }) {
  return new Promise((resolve) => {
    let answer = false;
    const yes = () => {
      answer = true;
      closeSheet();
    };
    const node = openSheet(
      { title },
      el("p", { text, hook: `${hook}-text` }),
      el("div", { class: "sheet-actions" }, [
        button({ text: t("core.cancel"), onClick: closeSheet, hook: `${hook}-cancel` }),
        button({ text: confirm, kind, onClick: yes, hook: `${hook}-confirm` }),
      ]),
    );
    node.addEventListener("sheetclosed", () => resolve(answer));
  });
}
