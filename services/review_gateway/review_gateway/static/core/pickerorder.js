// The PC's order for names in a picker (src/utils/picker_order.py), for the few lists whose own order also says what a
// form starts on: those keep the PC's order for the start and are sorted only where they are drawn.
const names = new Intl.Collator("en", { numeric: true, sensitivity: "base" });
export const byLabel = (items) => [...items].sort((one, other) => names.compare(one.label, other.label));
