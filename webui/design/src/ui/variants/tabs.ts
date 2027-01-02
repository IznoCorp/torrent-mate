// THE TAB BAR — one drawing, whatever page it lens.
//
// Split from `controls.ts` when that module reached its ceiling: a tab bar is a
// subject of its own, and `ui/tabs.tsx` is its one component.
import { cva } from "../cva";
import { tabBarBadge } from "./badge";

/**
 * The view tabs' row: a segmented control and, sometimes, a « more » button.
 *
 * Sticky at the top of its scrollport, so the lens a page is read through
 * stays reachable while the list under it scrolls.
 */
export const viewTabs = cva(
  "viewtabs flex gap-4 items-center pt-5 px-7 pb-4 sticky top-0 z-30 bg-background " +
    // IN THE TOP BAR on a desktop (`ui/in-top-bar.tsx`): no band of its own.
    "desk:static desk:p-0 desk:gap-3",
);

/** The segmented control itself. */
export const segment = cva(
  "seg flex-auto flex flex-wrap gap-2 p-2 bg-muted rounded-3 min-w-0 desk:flex-none desk:p-1",
);

/**
 * One tab of the segment.
 *
 * The selected state is an `aria-selected` VARIANT rather than a class: the
 * attribute is already there for assistive technology, and a second name for
 * the same fact is a second thing to keep in step.
 *
 * A TAB IS AS WIDE AS ITS LONGEST WORD AT LEAST, so large text never parts one: the tabs that no longer fit go to a
 * second line.
 *
 * A LABEL IS NEVER CUT (§ 12): too long for its share at 320 px, it wraps and
 * the bar grows, its count with it — an ellipsis there hid the very count the
 * tab exists to carry.
 */
export const segmentTab = cva(
  "flex-1 min-w-min min-h-[44px] [border:0] py-4 px-0 rounded-2 text-4 font-semibold " +
    "bg-transparent text-muted-foreground [overflow-wrap:break-word] " +
    "transition-[background-color,color] duration-200 ease-standard " +
    "aria-selected:bg-background aria-selected:text-foreground " +
    "aria-selected:[box-shadow:var(--mq-shadow-seg)] " +
    // AS WIDE AS ITS WORDS in the top bar, on one line.
    "desk:flex-none desk:min-h-[36px] desk:py-2 desk:px-5 desk:whitespace-nowrap",
);

/** The count a tab carries: the bar's badge, placed inline. */
export const segmentCount = (): string => tabBarBadge({ placement: "inline" });

/** The « more » button beside the segment, at the finger's floor. */
export const moreButton = cva(
  "more flex-none w-[44px] h-[44px] rounded-3 border border-border bg-transparent " +
    "text-muted-foreground grid place-items-center",
);
