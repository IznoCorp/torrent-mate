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
        add: "h-[32px] w-[32px] [background:var(--color-primary)] [&_svg]:w-[18px] [&_svg]:h-[18px]",
      },
    },
  },
);

/** The finger's target around the « + »: 44 px, over the poster's corner. */
export const cornerPress = cva(
  "absolute top-0 right-0 z-[1] grid h-[44px] w-[44px] place-items-center [border:0] bg-transparent p-0",
);

/** The selection's ring, in the corner the selection of the library uses. */
export const pickMark = cva(
  "pointer-events-none absolute top-[6px] left-[6px] grid h-[26px] w-[26px] place-items-center rounded-full border-2 " +
    "[&_svg]:w-[15px] [&_svg]:h-[15px]",
  {
    variants: {
      picked: {
        true: "border-primary [background:var(--color-primary)] text-primary-foreground",
        false: "border-white [background:var(--color-scrim-soft)] text-transparent",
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
