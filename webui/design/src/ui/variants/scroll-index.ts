// THE SCROLL INDEX: the rail beside a long list, and the landmark said in large.
import { cva } from "../cva";

/**
 * The list and its rail. With a rail, the list gives up a column at its end: the rail stands in the
 * page's own gutter and in that column, so it never covers a card, its button or a swiped row's.
 */
export const indexedList = cva("relative", {
  variants: { railed: { true: "pr-7", false: "" } },
  defaultVariants: { railed: false },
});

/** The column the rail travels in, the whole height of the list, over the gutter. */
export const indexTrack = cva("absolute top-0 bottom-0 -right-7 w-[28px] pointer-events-none");

/**
 * The rail, stuck in the port while the list passes under it.
 *
 * `touch-none` is what makes a thumb on it the rail's own: the browser scrolls nothing, and a drag
 * is not taken away halfway. The system's back gesture is not the browser's: a drag to the side is
 * left to it (`ui/scroll-index.tsx`).
 */
export const indexRail = cva(
  "sticky flex flex-col w-full rounded-full pointer-events-auto touch-none select-none cursor-pointer " +
    "[-webkit-touch-callout:none] text-muted-foreground " +
    "data-[held]:bg-muted has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-primary",
);

/** One landmark's place on the rail. The places are equal; the word is drawn where it has room. */
export const indexMark = cva(
  "flex-1 min-h-0 flex items-center justify-center text-1 font-semibold leading-none tabular-nums " +
    "data-[current]:text-primary-text data-[current]:font-bold",
);

/** A landmark whose word has no room, or which the word above already says. */
export const indexDot = cva("block w-[3px] h-[3px] rounded-full bg-current opacity-60");

/** The landmark under the thumb, in large, beside it: never under it. */
export const indexBubble = cva(
  "absolute right-[calc(100%+var(--spacing-5))] -translate-y-1/2 pointer-events-none z-10 grid place-items-center " +
    "min-w-[64px] h-[64px] px-6 rounded-4 border border-border bg-popover text-foreground font-bold whitespace-nowrap " +
    "[box-shadow:var(--mq-shadow-pop)]",
  {
    variants: { by: { letter: "text-8", month: "text-6 first-letter:uppercase" } },
    defaultVariants: { by: "letter" },
  },
);

/** The range the keyboard and a screen reader hold: there for them, drawn by the rail. */
export const indexRange = cva("absolute inset-0 w-full h-full opacity-0 pointer-events-none m-0");
