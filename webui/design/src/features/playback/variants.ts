// What « Lecture » draws and no shared component does: a person's initial, the amber bar of a playback's place, the
// figures at a history row's end, and the head of a detail.
import { cva } from "../../ui/cva";

/** A person's line on a row: the initial, then the name and the device, wrapping whole. */
export const who = cva("flex min-w-0 items-center gap-3 mt-2 text-2 [overflow-wrap:anywhere]");

/** A person's initial in a disc, and their picture over it. */
export const face = cva(
  "relative flex-none inline-grid place-items-center w-[22px] h-[22px] rounded-full overflow-hidden " +
    "bg-muted text-1 font-bold text-foreground [&_img]:absolute [&_img]:inset-0 [&_img]:w-full [&_img]:h-full [&_img]:object-cover",
);

/** The rows beside their detail: the one shown is marked. */
export const rows = cva("flex flex-col gap-4 [&_[aria-current]]:border-primary");

/** The bar of a playback's place and its two times, on one line. */
export const progressLine = cva("flex items-center gap-3 mt-3 text-1 text-muted-foreground tabular-nums whitespace-nowrap");

/** The bar itself, in the tone of what is playing. */
export const progressBar = cva(
  "block flex-1 min-w-0 h-[6px] rounded-full overflow-hidden appearance-none [border:0] bg-muted " +
    "[&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-primary [&::-moz-progress-bar]:bg-primary",
);

/** The times under a detail's bar. */
export const times = cva("flex justify-between mt-1 text-1 text-muted-foreground tabular-nums");

/** The hour and the time watched, at the end of a history row: figures that keep their width. */
export const rowEnd = cva("flex flex-none flex-col items-end gap-1 text-right tabular-nums whitespace-nowrap");

/** The head of a detail: the poster beside what it is. */
export const detailHead = cva("flex items-start gap-6 min-w-0 [&>span:first-child]:flex-none");

/** The poster of a detail's head. */
export const detailPoster = cva("relative block w-[96px] h-[144px] rounded-3 overflow-hidden bg-muted [&_img]:w-full [&_img]:h-full [&_img]:object-cover");

/** A detail's title. */
export const detailTitle = cva("m-0 text-7 font-semibold leading-[1.2] [overflow-wrap:anywhere]");

/** The day a group of history rows is under. */
export const dayHeading = cva("h2 m-0 mt-2 text-3 font-bold");

/** A heading with the way to the whole list at its end. */
export const headingLine = cva("flex items-center justify-between gap-4 [&_button]:[border:0] [&_button]:bg-transparent [&_button]:p-3 [&_button]:text-3 [&_button]:font-bold [&_button]:text-primary-text");
