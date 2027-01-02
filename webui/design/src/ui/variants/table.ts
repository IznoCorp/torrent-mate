// A TABLE OF MEDIA ON A DESKTOP, AS TYPED VARIANTS (choice 4B of 2027-01-01): a header of columns, and rows the
// windowed list draws one by one.
//
// EVERY ROW IS ITS OWN GRID, of the same columns as the header: the window adds and removes rows at its edges, so no
// one grid holds them all, and the columns line up because every track is a fixed size or a share of one width.
import { cva } from "../cva";

/** The columns, with the one of the ticks or without it. */
const COLUMNS = {
  true: "grid-cols-[44px_minmax(0,5fr)_60px_60px_minmax(0,9fr)]",
  false: "grid-cols-[minmax(0,5fr)_60px_60px_minmax(0,9fr)]",
} as const;

/** The header: it stays at the port's top while the rows pass under it. */
export const tableHead = cva(
  "sticky top-0 z-20 grid items-center gap-x-5 h-[calc(36*var(--text-unit))] bg-background border-b border-border " +
    "text-2 font-semibold text-muted-foreground",
  { variants: { ticks: COLUMNS } },
);

/**
 * What orders by a column: its name, and the arrow of the order in force. THE SIDE IS READ OFF ITS CELL: said in the
 * button's own data, it made another control of it, and a second quick press was refused (`lib/tap-guard.ts`).
 */
export const tableSort = cva(
  "inline-flex items-center gap-2 [border:0] bg-transparent p-0 h-full text-2 font-semibold " +
    "hover:text-foreground aria-pressed:text-foreground [&_svg]:size-[14px] [&_svg]:invisible " +
    "aria-pressed:[&_svg]:visible [[aria-sort=ascending]>&_svg]:rotate-180",
);

/* FROM 1680 px A ROW IS SHORTER: a wide screen shows more titles, so the synopsis takes one line there. */

/** One row. What it opens covers it whole, so a press anywhere but on its tick opens it. */
export const tableRow = cva(
  "relative grid items-center gap-x-5 min-h-[57px] min-[1680px]:min-h-[48px] py-2 min-[1680px]:py-1 border-b border-border text-2 text-muted-foreground " +
    "hover:bg-muted has-[[aria-checked=true]]:bg-muted",
  { variants: { ticks: COLUMNS } },
);

/** What opens the medium: its poster and its title, whole. */
export const tableOpen = cva(
  "flex items-center gap-4 min-w-0 w-full [border:0] bg-transparent p-0 text-left text-foreground " +
    "select-none [-webkit-touch-callout:none] after:content-[''] after:absolute after:inset-0",
);

/** The poster's box, over the card's own frame. */
export const tablePoster = cva("flex-none w-[30px]! h-[45px] min-[1680px]:w-[25px]! min-[1680px]:h-[38px] rounded-1 self-center! [&_*]:text-1!");

/** The title, whole: it wraps, never cut (§ 12). */
export const tableTitle = cva("min-w-0 text-3 font-semibold [overflow-wrap:anywhere]");

/** The synopsis: two lines of it, one on a wide screen. */
export const tableOverview = cva(
  "[display:-webkit-box] [-webkit-line-clamp:2] min-[1680px]:[-webkit-line-clamp:1] [-webkit-box-orient:vertical] overflow-hidden leading-[1.4]",
);

/** The tick's cell, above what opens the row, and as tall as it: a near miss ticks, it opens nothing. */
export const tableTick = cva(
  "group relative z-[1] self-stretch grid place-items-center w-[44px] min-h-[44px] [border:0] bg-transparent p-0",
);

/** The place of a row still being read. */
export const tableAwaited = cva("h-[57px] min-[1680px]:h-[48px] border-b border-border");
