// THE SPLIT VIEW'S THREE BOXES. Narrow, none takes one: the page is drawn as if they were not there.
import { cva } from "../cva";

/** The two side by side: the list at its width, the detail at the reading column's at most. */
export const splitView = cva("", {
  variants: {
    beside: {
      true: "grid grid-cols-[minmax(0,var(--tm-split-list-w))_minmax(0,var(--tm-column-w))] "
        + "items-start gap-x-[var(--tm-split-gap)]",
      false: "contents",
    },
  },
});

/** The list: it stays at the left while the detail is read, scrolling by itself where it is taller than the page. */
export const splitList = cva("", {
  variants: {
    beside: {
      // The padding given back by the margin keeps a focused row's ring inside what scrolls.
      true: "flex flex-col sticky top-0 min-w-0 overflow-y-auto p-1 -m-1 "
        + "max-h-[calc(100dvh-var(--tm-head-h)-var(--tm-save-bar-h,0px))]",
      false: "contents",
    },
  },
});

/** The detail: a column as the page's own. */
export const splitDetail = cva("", {
  variants: { beside: { true: "flex flex-col gap-7 min-w-0", false: "contents" } },
});
