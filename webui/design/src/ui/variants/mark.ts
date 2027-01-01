// THE MARK ON A POSTER AND THE WORD UNDER IT, one corner for every state.
import { cva } from "../cva";

/** A gallery cell holding a poster and what is said of it. */
export const markedTile = cva("relative min-w-0");

/** The corner's disc: its tone says the state, its glyph says it again. */
export const cornerMark = cva(
  "pointer-events-none grid place-items-center rounded-full text-primary-foreground text-2 font-bold " +
    "border-2 border-background [&_svg]:w-[14px] [&_svg]:h-[14px]",
  {
    variants: {
      tone: {
        held: "absolute top-[6px] right-[6px] h-[26px] min-w-[26px] px-2 [background:var(--color-success)]",
        followed: "absolute top-[6px] right-[6px] h-[26px] min-w-[26px] px-2 [background:var(--color-info)] [&_svg]:fill-current",
        partial: "absolute top-[6px] right-[6px] h-[26px] min-w-[26px] px-2 [background:var(--color-warning)]",
      },
    },
  },
);

/** The word under the poster, in the tone of its mark. */
export const markWord = cva("", {
  variants: {
    tone: {
      held: "text-success-text",
      followed: "text-info-text",
      partial: "text-warning-text",
      missing: "text-muted-foreground",
      unknown: "text-muted-foreground",
    },
  },
});
