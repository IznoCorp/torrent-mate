// What the remote draws. THE DOCK NEVER MOVES: it is anchored at the bottom and each of its lines has a fixed height —
// the television and the time 56, the bar 50, the five buttons 84, the tracks 52 under 8 — so nothing shifts when what
// plays, or what a television takes, changes.
import { cva } from "../../ui/cva";

/** The remote as a screen of its own: one column, or two where the phone lies down. */
export const remoteScreen = cva(
  "flex-1 min-h-0 flex flex-col pb-[var(--tm-bottom-bar-h,0px)] "
    + "lying:grid lying:grid-cols-[minmax(0,1fr)_calc(376px+env(safe-area-inset-right))] lying:grid-rows-[minmax(0,1fr)]",
);

/** The upper part: what plays, what follows, and the tabs that choose it. Only the list scrolls. */
export const remoteUpper = cva(
  "relative flex-1 min-h-0 flex flex-col pt-2 pl-[calc(var(--spacing-7)+env(safe-area-inset-left))] "
    + "pr-[calc(var(--spacing-7)+env(safe-area-inset-right))] lying:pr-7",
);

/** The dock, under the thumb. */
export const remoteDock = cva(
  "flex-none flex flex-col border-t border-border bg-popover pt-2 "
    + "pb-[calc(env(safe-area-inset-bottom)+8px)] pl-[calc(var(--spacing-7)+env(safe-area-inset-left))] "
    + "pr-[calc(var(--spacing-7)+env(safe-area-inset-right))] min-h-[calc(262px+env(safe-area-inset-bottom))] "
    + "lying:border-t-0 lying:border-l lying:justify-end lying:pl-7 lying:min-h-0",
);

/** The first line: the television chosen at the left, the end and the time left at the right, on two short lines. */
export const remoteFirst = cva("flex flex-none items-center justify-between gap-5 min-h-[56px]");

export const televisionPill = cva(
  "inline-flex min-w-0 items-center gap-4 min-h-[48px] px-6 rounded-full border border-border bg-transparent "
    + "font-semibold text-4 [&_svg]:w-[17px] [&_svg]:h-[17px] [&_svg]:flex-none [&_svg]:text-muted-foreground",
);

export const sideWords = cva("flex flex-none flex-col text-right text-3 leading-[1.35] text-muted-foreground tabular-nums", {
  variants: { tone: { danger: "text-danger-text", plain: "" } },
  defaultVariants: { tone: "plain" },
});

/** The five buttons: the neighbours at the two edges, the three middle ones read as a group. */
export const transportLine = cva("flex flex-none items-center justify-center gap-5 h-[84px]");

export const transportButton = cva(
  "flex flex-none flex-col items-center justify-center border-0 "
    + "disabled:opacity-40 aria-busy:opacity-70 [&_b]:text-4 [&_b]:font-bold",
  {
    variants: {
      kind: {
        side: "w-[48px] h-[56px] rounded-4 bg-transparent text-foreground active:bg-muted [&_svg]:w-[22px] [&_svg]:h-[22px]",
        jump: "w-[52px] h-[72px] rounded-4 bg-transparent text-foreground active:bg-muted [&_svg]:w-[28px] [&_svg]:h-[28px]",
        main: "relative w-[76px] h-[76px] rounded-full bg-primary text-primary-foreground "
          + "[&_svg]:w-[32px] [&_svg]:h-[32px]",
      },
      end: { start: "mr-auto", finish: "ml-auto", none: "" },
    },
    defaultVariants: { end: "none" },
  },
);

/** The ring a button out shows until the television has done it. */
export const takenRing = cva(
  "absolute inset-[-4px] rounded-full border-2 border-transparent border-t-primary motion-safe:animate-spin",
);

/**
 * The tracks: the language and the subtitles share the width, and the volume, where taken, stands in the narrow middle
 * place, kept either way — so that one television taking more moves no button.
 */
export const trackLine = cva("grid flex-none grid-cols-[minmax(0,1fr)_56px_minmax(0,1fr)] gap-1 mt-4 min-h-[52px] "
  + "desk:w-full desk:max-w-[520px] desk:mx-auto");

export const trackButton = cva(
  "flex min-w-0 min-h-[52px] items-center justify-center rounded-3 border-0 bg-transparent "
    + "disabled:opacity-40 active:bg-muted [&_svg]:w-[19px] [&_svg]:h-[19px] [&_svg]:flex-none [&_svg]:text-muted-foreground "
    + "[&_b]:block [&_b]:text-3 [&_b]:font-semibold [&_small]:block [&_small]:max-w-full [&_small]:truncate [&_small]:text-2 "
    + "[&_small]:text-muted-foreground",
  {
    variants: {
      place: {
        audio: "col-start-1 gap-5 text-left", subtitles: "col-start-3 gap-5 text-left",
        volume: "col-start-2 flex-col gap-1 text-center",
      },
    },
  },
);

export const trackHint = cva("col-span-3 col-start-1 m-0 self-center text-center text-2 text-muted-foreground");

/** The message's plate, over the foot of the list: it moves nothing. */
export const platePlace = cva("relative h-0");

export const plate = cva(
  "absolute left-0 right-0 bottom-[70px] flex items-center gap-4 min-h-[46px] py-2 pl-6 pr-2 rounded-4 border "
    + "border-border bg-popover text-4 shadow-lg [&_svg]:w-[17px] [&_svg]:h-[17px]",
  { variants: { tone: { plain: "", warn: "text-warning-text", danger: "text-danger-text" } }, defaultVariants: { tone: "plain" } },
);

export const plateAct = cva(
  "flex-none min-h-[44px] px-6 rounded-3 border-0 font-semibold text-primary-text "
    + "[background:color-mix(in_oklab,var(--color-primary)_14%,transparent)]",
);

/** The head: what plays, its picture beside its name; the whole opens its sheet. */
export const head = cva("flex w-full items-center gap-6 py-2 pb-4 border-0 bg-transparent text-left rounded-3");

export const still = cva("block flex-none overflow-hidden rounded-2 bg-muted [&_img]:h-full [&_img]:w-full [&_img]:object-cover", {
  variants: {
    size: {
      head: "w-[124px] aspect-video lying:w-[80px]", row: "w-[88px] aspect-video", film: "w-[58px] aspect-[2/3]",
      poster: "w-[34px] mx-[27px] aspect-[2/3]", wide: "w-full max-h-[180px] aspect-video",
      big: "w-[260px] aspect-video", bigFilm: "w-[150px] aspect-[2/3]",
      strip: "w-[64px] aspect-video", stripFilm: "w-[30px] aspect-[2/3]", pane: "w-[192px] aspect-video",
    },
  },
});

export const listScroll = cva(
  "flex flex-1 min-h-0 flex-col overflow-y-auto overscroll-contain "
    + "mx-[calc(var(--spacing-7)*-1)] px-7",
);

/** The line of the list: its count and its act, or the seasons; it stays at the foot, beside the tabs. */
export const listLine = cva(
  "sticky bottom-0 order-last flex flex-none items-center justify-between gap-4 min-h-[48px] -mx-7 px-7 "
    + "border-t border-border bg-background text-3 text-muted-foreground",
);

export const listRows = cva("flex flex-1 flex-col");

export const listRow = cva("flex items-center border-t border-border first:border-t-0 bg-background", {
  variants: { current: { true: "[&_b]:text-primary-text", false: "" }, held: { true: "relative rounded-3 shadow-lg", false: "" } },
  defaultVariants: { current: false, held: false },
});

export const rowOpen = cva(
  "flex flex-1 min-w-0 items-center gap-6 min-h-[66px] py-4 border-0 bg-transparent text-left "
    + "[&_b]:block [&_b]:text-4 [&_b]:font-semibold [&_small]:block [&_small]:mt-1 [&_small]:text-3 [&_small]:text-muted-foreground",
);

export const rowAct = cva(
  "grid flex-none place-items-center w-[44px] h-[52px] -mr-5 border-0 bg-transparent rounded-3 [&_svg]:w-[20px] [&_svg]:h-[20px]",
  { variants: { kind: { play: "text-primary-text", grip: "text-muted-foreground touch-none cursor-grab disabled:opacity-30" } } },
);

export const textAct = cva(
  "inline-flex items-center justify-center gap-3 min-h-[44px] px-4 border-0 bg-transparent text-4 font-semibold "
    + "whitespace-nowrap text-primary-text disabled:opacity-40 [&_svg]:w-[17px] [&_svg]:h-[17px]",
);

export const note = cva("px-2 py-8 text-4 leading-[1.5] text-muted-foreground [&_b]:block [&_b]:text-5 [&_b]:text-foreground");

/**
 * One of the remote's panels, ABOVE THE SHEET'S DRAG BAND: they are short, and the band's 88 px lay over their first
 * choice, which no tap reached on a phone. The sheet is still dragged by its handle and its title.
 */
export const remotePanel = cva("relative z-[2]");

/** Around a list's pill: a finger's height for its tap, the pill keeping its own. */
export const pillReach = cva("inline-flex min-h-[44px] items-center");

/** The whole of an episode's row on its show's sheet, under a finger: it opens the episode's panel. */
export const episodeOpen = cva("absolute inset-0 border-0 bg-transparent p-0 active:bg-muted/40");

/** The states where nothing is commanded. */
export const emptyState = cva(
  "mx-auto flex w-full max-w-[420px] flex-col items-center gap-4 px-4 pt-5 pb-4 text-center "
    + "[&>svg]:w-[36px] [&>svg]:h-[36px] [&>svg]:text-muted-foreground [&_h3]:m-0 [&_h3]:text-7 [&_h3]:leading-[1.25] "
    + "[&_p]:m-0 [&_p]:text-5 [&_p]:leading-[1.5] [&_p]:text-muted-foreground [&_ol]:m-0 [&_ol]:pl-9 [&_ol]:text-left "
    + "[&_ol]:text-5 [&_ol]:text-muted-foreground",
);

export const dockActs = cva("flex flex-col gap-4 pt-7");

export const recentTiles = cva("flex gap-6 pb-7 [&_button]:flex [&_button]:w-[84px] [&_button]:flex-col [&_button]:border-0 [&_button]:bg-transparent [&_button]:p-0 [&_button]:text-left [&_b]:mt-3 [&_b]:text-4 [&_b]:font-semibold");

/** Beside a list on a desktop: the head, the player under it, the lists under or beside. */
export const pane = cva("@container flex h-full min-h-0 flex-col px-7 pt-4");

export const paneSplit = cva("flex flex-1 min-h-0 flex-col @[1100px]:flex-row @[1100px]:gap-9");

export const panePlayer = cva("flex-none pb-5 @[1100px]:w-[55%] @[1100px]:overflow-y-auto");

export const paneLists = cva("flex flex-1 min-h-0 flex-col border-t border-border pt-5 @[1100px]:border-t-0 @[1100px]:pt-0");

/** The strip above the bottom bar, on every page. ITS PLACE IS FIXED, so its words grow by a quarter at most, and it with them. */
export const strip = cva(
  "absolute left-0 right-0 bottom-[calc(var(--tm-bottom-bar-h,0px)+var(--tm-save-bar-h,0px))] desk:left-[var(--tm-rail-w)] "
    + "z-[29] flex h-[calc(23px+38*var(--text-unit-held))] items-center gap-2 border-t border-border bg-popover py-3 pl-[calc(var(--spacing-5)+env(safe-area-inset-left))] "
    + "pr-[calc(var(--spacing-4)+env(safe-area-inset-right))]",
);

export const stripOpen = cva(
  "flex flex-1 min-w-0 min-h-[48px] items-center gap-5 border-0 bg-transparent p-0 text-left "
    + "[&_b]:block [&_b]:truncate [&_b]:[font-size:calc(13*var(--text-unit-held))] [&_b]:font-semibold "
    + "[&_small]:block [&_small]:truncate [&_small]:[font-size:calc(12*var(--text-unit-held))] [&_small]:text-muted-foreground",
);

export const stripButton = cva(
  "flex flex-none items-center justify-center gap-2 h-[48px] border-0 rounded-3 disabled:opacity-40 [&_svg]:w-[20px] [&_svg]:h-[20px]",
  { variants: { kind: { main: "w-[52px] bg-primary text-primary-foreground", jump: "w-[64px] bg-transparent text-foreground" } } },
);

export const stripBar = cva("absolute bottom-0 left-0 h-[3px] bg-primary");

/** One television, on « Lecture ». */
export const televisionCard = cva(
  "flex w-full min-h-[80px] items-center gap-6 rounded-3 border bg-card p-4 text-left",
  { variants: { chosen: { true: "border-primary", false: "border-border" } } },
);

/** A start button of a sheet: the act and the episode on top, the television under. */
export const startSplit = cva("flex gap-2");

export const startButton = cva(
  "flex flex-1 min-w-0 min-h-[54px] items-center justify-center gap-4 rounded-3 border-0 bg-primary px-6 "
    + "font-semibold text-primary-foreground [&_svg]:w-[18px] [&_svg]:h-[18px] [&_svg]:flex-none "
    + "[&_span]:min-w-0 [&_span]:truncate [&_small]:block [&_small]:truncate [&_small]:text-3 [&_small]:font-medium",
);

export const startCaret = cva(
  "grid flex-none w-[54px] min-h-[54px] place-items-center rounded-3 border-0 bg-primary text-primary-foreground [&_svg]:w-[20px] [&_svg]:h-[20px]",
);
