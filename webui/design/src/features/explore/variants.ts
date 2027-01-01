// The exploration pages' own shapes.
import { cva } from "../../ui/cva";

/**
 * The port of an exploration screen. NO READING COLUMN: a gallery takes the width it is given, on a desktop too.
 */
export const explorePort = cva(
  "port @container/port flex-auto min-h-0 overflow-y-auto overflow-x-clip overscroll-y-none " +
    "[-webkit-overflow-scrolling:touch] pb-[calc(var(--tm-bottom-bar-h,0px)+var(--tm-notice-h,0px)+var(--spacing-7))]",
);

/** The page: the head beside the list once the port is wide, above it on a phone. */
export const explorePage = cva(
  "flex flex-col gap-4 px-7 pb-8 @min-[900px]/port:pt-3 @min-[900px]/port:grid @min-[900px]/port:grid-cols-[minmax(0,248px)_minmax(0,1fr)] " +
    "@min-[900px]/port:gap-9 @min-[900px]/port:items-start",
);

/** The face beside the name on a phone, above it once the head stands beside the list. */
export const exploreFace = cva(
  "flex-none overflow-hidden grid place-items-center bg-muted text-6 font-bold text-muted-foreground " +
    "[&>img]:w-full [&>img]:h-full [&>img]:object-cover w-[60px] h-[60px] " +
    "@min-[900px]/port:w-full @min-[900px]/port:h-auto @min-[900px]/port:aspect-[4/5]",
  {
    variants: {
      shape: {
        person: "rounded-full @min-[900px]/port:rounded-4",
        // A LOGO IS DRAWN DARK ON NOTHING: it stands on white in both themes.
        studio: "rounded-3 bg-white [&>img]:object-contain [&>img]:p-3 @min-[900px]/port:aspect-[2/1]",
      },
    },
  },
);

/** The name, whole however long. */
export const exploreName = cva("m-0 text-6 font-semibold leading-[1.12] tracking-[-0.02em] [overflow-wrap:anywhere] @min-[900px]/port:text-7");

/** A fold: its label, its hint and its count. */
export const foldHead = cva(
  "flex w-full items-center gap-4 rounded-3 border border-border bg-card px-6 min-h-[52px] text-left text-3 [&_svg]:h-[16px] [&_svg]:w-[16px]",
);

/** A row of « À venir ». */
export const aheadRow = cva(
  "grid grid-cols-[40px_minmax(0,1fr)_auto] items-center gap-5 rounded-3 border border-border bg-card p-4",
);

/** « À venir » folded: one line, whatever its nearest title is called. */
export const aheadHead = cva("flex w-full items-center gap-4 [border:0] bg-transparent p-0 min-h-[44px] text-left text-3 [&_svg]:h-[16px] [&_svg]:w-[16px]");

/** The meter's track and its two parts. */
export const meterTrack = cva("flex h-[4px] @min-[900px]/port:h-[6px] gap-[2px] overflow-hidden rounded-full bg-muted");

/** The cards of a list: one column on a phone, as many as the port holds on a desktop. */
export const cardGrid = cva("grid grid-cols-[minmax(0,1fr)] gap-4 desk:grid-cols-[repeat(auto-fill,minmax(430px,1fr))]");
