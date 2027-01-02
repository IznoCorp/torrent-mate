// THE TILE AND THE POSTER GRID, AS TYPED VARIANTS — the picture every gallery draws.
//
// A FILE OF ITS OWN, because the tile is one subject and the files the barrel
// re-exports had no room left for it under the module ceiling.
//
// EVERY FACTORY KEEPS ITS IDENTITY CLASS AT THE FRONT, but two. A rule reads
// `.sel` and `.tilebadge`, and R77 reads the suggestion feed's grid by its first
// class, `gallery`. `tile()` and
// `tileSubtitle()` lead with a utility and the markup writes `tile` and `fr`
// beside them: `fr` is claimed by the fact rows' value already.
import { cva } from "../cva";

/**
 * A grid of posters: three columns on a phone, one more at each width the port
 * reaches, up to eight, and past that as many as fit at that size. A container query, because the frame is narrower than the window it
 * sits in, and the port is what the columns have room in.
 *
 * ITS TILES SIT AT THE TOP OF THEIR ROW. A tile is a `<button>`, and a stretched
 * button centres what it holds: since titles wrap (B-584), a tile whose title
 * took one line drew its poster 8 to 15 px below a neighbour's whose title took
 * three.
 */
export const posterGrid = cva(
  "gallery grid grid-cols-[repeat(3,minmax(0,1fr))] items-start gap-5 " +
    "@min-[460px]/port:grid-cols-[repeat(4,minmax(0,1fr))] " +
    "@min-[620px]/port:grid-cols-[repeat(5,minmax(0,1fr))] " +
    "@min-[820px]/port:grid-cols-[repeat(6,minmax(0,1fr))] " +
    // AND ON BY THE TILE'S WIDTH on a desktop (DECIDED 5 = B): 7 from ≈ 1 100 px of gallery, 8 from
    // ≈ 1 300, so a tile stays ≈ 160–180 px — the same tile, more of the library per screen.
    // FROM 1 300 THE TILE'S WIDTH DECIDES: eight there, and one more for each further tile that fits,
    // where a wider screen only made the posters grow (16 rows' worth at 1920 as at 2560).
    "@min-[1100px]/port:grid-cols-[repeat(7,minmax(0,1fr))] " +
    "@min-[1300px]/port:grid-cols-[repeat(auto-fill,minmax(150px,1fr))]",
);

/**
 * A tile: a poster, its title and a line under it, as one control. A `group`,
 * because a pressed tile repaints its poster and its check from its own
 * `aria-pressed`. A MUTED tile dims, and says `off` for the readers that ask.
 */
export const tile = cva(
  "group relative min-w-0 [border:0] [background:transparent] p-0 text-left block w-full " +
    // A HOVER GROUND (DECIDED 6 = B), spread past the tile by a shadow so the gallery's grid does
    // not move: the pointer sees which poster it would open.
    "rounded-3 hover:[background:var(--color-muted)] hover:shadow-[0_0_0_6px_var(--color-muted)] " +
    // A held tile offers the long press, never the browser's own menu or a drag of its picture.
    "select-none [-webkit-touch-callout:none] [&_img]:[-webkit-user-drag:none] [&_img]:[-webkit-touch-callout:none]",
  { variants: { muted: { true: "off" } } },
);

/** The poster's box, its size declared so a late picture moves nothing. */
export const tilePoster = cva(
  "p block w-full aspect-[2/3] rounded-2 text-8 leading-none overflow-hidden bg-muted " +
    "group-aria-pressed:[outline:2px_solid_var(--color-primary)] group-aria-pressed:[outline-offset:-2px] " +
    // The picture fills the box it is given, at the box's size and not its own.
    "[&>img]:relative [&>img]:grid [&>img]:place-items-center [&>img]:w-full [&>img]:h-full " +
    "[&>img]:object-cover [&>img]:overflow-hidden " +
    "[&>img]:[background:linear-gradient(to_bottom_right,color-mix(in_oklab,var(--color-primary)_50%,transparent),var(--color-card),var(--color-muted))]",
  // MUTED, THE PICTURE ALONE DIMS. Where it is missing, its title is written there: it keeps its ink, on a ground
  // that loses the mark's colour instead.
  { variants: { muted: { true: "[&>img]:opacity-[0.42] [&>.pfall]:[background:var(--color-muted)]" } } },
);

/** The title, whole: it wraps under the poster rather than being cut (§ 12). */
export const tileTitle = cva("nm block text-2 mt-2 [overflow-wrap:anywhere]", {
  variants: { muted: { true: "text-muted-foreground" } },
});

/** The line under the title, on one line, its figures aligned. */
export const tileSubtitle = cva(
  "block text-1 text-muted-foreground tabular-nums whitespace-nowrap overflow-hidden text-ellipsis",
);

/**
 * The badge over a poster's corner.
 *
 * EVERY TONE CARRIES ITS FILL (B-498). A rating reads over the neutral scrim;
 * a follow's status badge wears the tone its chip says, solid, with the dark
 * ink the primary action uses over a light fill. The status fills named custom
 * properties no stylesheet declared, so the badge was a bare ring and its
 * figure over the picture — the tone that sorts the grid at a glance was gone.
 */
export const tileBadge = cva(
  "tilebadge absolute top-[5px] right-[5px] grid place-items-center h-[calc(17*var(--text-unit))] min-w-[calc(17*var(--text-unit))] py-0 px-2 " +
    "rounded-full border-2 border-background text-1 font-bold",
  {
    variants: {
      tone: {
        overlay: "[background:var(--color-tile-overlay)] text-white",
        warning: "[background:var(--color-warning)] text-primary-foreground",
        info: "[background:var(--color-info)] text-primary-foreground",
        waiting: "[background:var(--color-waiting)] text-primary-foreground",
        neutral: "[background:var(--color-neutral-signal)] text-primary-foreground",
      },
    },
  },
);

/**
 * THE TICK OF A MEDIUM THE LIBRARY HOLDS: small and quiet, in the poster's corner (the operator, 2027-01-01: « juste une
 * coche dans un coin du poster »). White on the dark scrim, so that it reads on a light picture as on a dark one.
 */
export const heldTick = cva(
  "pointer-events-none absolute top-[5px] right-[5px] grid place-items-center w-[18px] h-[18px] rounded-full " +
    "[background:var(--color-tile-overlay)] text-white [&>svg]:w-[11px] [&>svg]:h-[11px]",
);

/** Which tone a badge is drawn in. */
export type TileBadgeTone = "overlay" | "warning" | "info" | "waiting" | "neutral";

/**
 * The selection check. Over a tile it is a ring in the poster's corner that fills
 * when the tile is pressed; in a selection row it stands in line, and the row
 * paints the pressed state itself.
 */
export const selectionCheck = cva("sel", {
  variants: {
    within: {
      tile:
        "absolute top-[6px] left-[6px] w-[21px] h-[21px] rounded-full border-2 border-white " +
        "[background:var(--color-scrim-soft)] grid place-items-center text-transparent " +
        "[&_svg]:w-[13px] [&_svg]:h-[13px] group-aria-pressed:[background:var(--color-primary)] " +
        "group-aria-pressed:border-primary group-aria-pressed:text-primary-foreground",
      row: "static flex-[0_0_auto]",
    },
  },
});
