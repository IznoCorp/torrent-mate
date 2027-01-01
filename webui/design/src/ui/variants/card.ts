// THE CARD, AS TYPED VARIANTS — the blocks every list row is built from.
//
// A FILE OF ITS OWN, because the card is one subject and the other files the
// barrel re-exports had no room left for it under the module ceiling.
//
// EVERY FACTORY KEEPS ITS IDENTITY CLASS AT THE FRONT, and two readers are why.
// The document-level delegation finds a foot's title through `.card` and
// `.ctitle`; and the residue stylesheet selected those names for the cards
// the engine built as strings, each declaration below being that stylesheet's
// own, term for term.
import { cva } from "../cva";

/**
 * A list of cards on a desktop (choice 1A): as many columns as it holds, a section's header and its folds
 * across them. The order read stays the document's, row by row, and a card takes its line's height.
 */
export const cardColumns = cva(
  "desk:grid desk:grid-cols-[repeat(auto-fill,minmax(430px,1fr))] desk:gap-4 " +
    "desk:[&>.sechead]:col-span-full desk:[&>*>.card]:h-full",
);

/** A card: its poster or its folder beside a column, in one frame. */
export const card = cva(
  "card relative grid grid-cols-[auto_1fr] w-full items-stretch rounded-3 border border-border bg-card " +
    // A HOVER GROUND (DECIDED 6 = B): the pointer sees what it would open. `hover:` is Tailwind's,
    // behind `@media (hover: hover)`, so a finger never leaves it stuck.
    "hover:bg-muted " +
    "overflow-hidden [transition:transform_var(--duration-2)_var(--ease-standard)] " +
    // The swipe gesture writes `dragging` straight to the card while a finger holds it.
    "[&.dragging]:transition-none " +
    // A LANDING NAMED THIS CARD (« Voir la carte de la saison »): it wears the
    // focus ring the base layer draws — the same outline, never a new one.
    "data-[landed]:[outline:2px_solid_var(--color-primary)] data-[landed]:[outline-offset:2px]",
  {
    variants: {
      // A DENSE CARD'S FACTS ALL HOLD IN ITS POSTER'S HEIGHT: one height for a list, four cards under the eye at 390 px.
      dense: { true: "min-h-[120px]", false: "min-h-[126px]" },
    },
    defaultVariants: { dense: false },
  },
);

/**
 * The column beside the poster: the top, then the strip, then the foot.
 *
 * `centred` IS A TORRENT ROW'S (`[&>.ctop:last-child]:my-auto`): a card with no strip and no foot is
 * at least as tall as its poster or folder (126 px), and on a wide window a torrent's few lines fall
 * short of that; left at the top, the difference was a blank band UNDER the last line (row 440).
 * Centred, the spare height is shared above and below, as the strip's is. It is the caller's to ask:
 * the library, follows, discover and season cards keep their text at the top. It is the column's
 * rule, not the top's: a resolution card draws its top straight in the card, a grid item beside its
 * poster, which an auto margin would shrink to its content.
 */
export const cardContent = cva("ccol flex min-w-0 flex-1 flex-col", {
  variants: {
    centred: { true: "[&>.ctop:last-child]:my-auto", false: "" },
    // What its body answers for (`cardBody`).
    dense: { true: "relative px-4 py-3 [&>.ctop]:flex-1", false: "p-4" },
  },
  defaultVariants: { centred: false, dense: false },
});

/**
 * The card's top row: the body, and whatever sits at its right edge.
 *
 * IT KEEPS THE STRIP AT A DISTANCE ITSELF: the strip's own top margin is `auto` (below), so the gap
 * above it is this one when the column is full and the card's spare height when it is not.
 *
 * DRAWN STRAIGHT IN THE CARD, it takes both of the card's columns: in the first alone, it was as wide as its
 * words, and « Choisir » stood in the middle of a candidate with no synopsis. In a column it is no grid item.
 */
export const cardTop = cva("ctop flex min-w-0 col-[1/-1] items-center gap-5 [&:has(+_.strip)]:mb-4 [&:has(+_.striprow)]:mb-4");

/**
 * The card's body — the control that opens the panel, or a plain block where
 * the card is itself the control. A button inheriting nothing from the browser.
 */
export const cardBody = cva("cbody min-w-0 flex-1 text-left [border:0] [background:transparent] p-0", {
  variants: {
    // A DENSE CARD IS ONE CONTROL (the operator, 2027-01-01): its poster opens the sheet, all the rest its panel, so the
    // body answers for the margins around its words too.
    dense: { true: "flex flex-col self-stretch after:absolute after:inset-0 after:content-['']", false: "block" },
  },
  defaultVariants: { dense: false },
});

/**
 * The title: the identity everything else is addressed by. It is NEVER cut
 * (§ 12, « Rien d'essentiel n'est tronqué »): it wraps, takes its whole line,
 * and the card grows.
 */
export const cardTitle = cva("ctitle block text-4 font-semibold [overflow-wrap:anywhere]");

/** The sub-line, whole: it wraps as the title does. */
export const cardSubtitle = cva("csub block mt-1 text-2 text-muted-foreground [overflow-wrap:anywhere]");

/**
 * The reason a card is where it is. It NEVER truncates (§12, R48): it is what
 * the operator decides on, so it wraps and the card grows.
 */
export const cardReason = cva(
  "creason block mt-1 text-2 leading-[1.4] text-muted-foreground [&_b]:text-foreground [&_b]:font-semibold",
);

/** The reason on a dense card: a line, or two, the whole of it being its panel's to say. */
export const cardReasonLines = cva(
  "creason mt-1 text-2 leading-[1.4] text-muted-foreground [display:-webkit-box] [-webkit-box-orient:vertical] overflow-hidden",
  { variants: { lines: { 1: "[-webkit-line-clamp:1]", 2: "[-webkit-line-clamp:2]" } }, defaultVariants: { lines: 1 } },
);

/** A fact held on one line, cut by an ellipsis: its panel says it whole. */
export const cardOneLine = cva("block min-w-0 max-w-full truncate");

/**
 * A synopsis. It is background, not a reason, so it clamps — which keeps a
 * list scannable — and that is why the two are separate blocks.
 */
export const cardOverview = cva(
  "cov [display:-webkit-box] [-webkit-line-clamp:4] text-ellipsis [-webkit-box-orient:vertical] overflow-hidden " +
    "mt-2 text-2 leading-[1.4] text-muted-foreground",
);

/**
 * The state line: what the medium is, at a glance.
 *
 * A CHIP ON IT WRAPS its words when it alone is wider than the line (§ 12, a
 * text is never cut: the broken obligation's dated chip at 320 px, B-607). A
 * chip that fits still reads on one line, since a wrapping row breaks before an
 * item before it shrinks one.
 */
export const cardMeta = cva("cmeta flex items-center gap-2", {
  variants: { dense: { true: "mt-2", false: "mt-3 flex-wrap [&>.chip]:whitespace-normal" } },
  defaultVariants: { dense: false },
});

/** A numeric aside. */
export const cardCaption = cva("caption text-2 text-muted-foreground");

/** How much of a medium is owned, in figures that keep their width as they change. */
export const cardFraction = cva("frac text-2 font-bold tabular-nums");

/** A rating, in a ring of the tone that says it is good. */
export const cardRating = cva(
  "crating text-1 font-bold py-1 px-3 rounded-full border " +
    "[border-color:color-mix(in_oklab,var(--color-success)_40%,transparent)] text-success ml-3",
);

/**
 * A byte count under way — a download's progress, filled in the tone of a
 * transfer. NOT the strip, which says which STEP a journey stands at: this says
 * how much of one step is done. The native element, so a screen reader says it.
 */
export const cardProgress = cva(
  "cprogress block w-full h-[6px] mt-3 rounded-full overflow-hidden appearance-none [border:0] bg-muted " +
    "[&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-info [&::-moz-progress-bar]:bg-info",
);

/** The same count on a dense card: a line over its strip, in the strip's own room, so a copy that begins takes no height. */
export const cardProgressOnStrip = cva(
  "cprogress absolute inset-x-0 top-0 block w-full h-[3px] rounded-full overflow-hidden appearance-none [border:0] bg-muted " +
    "[&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-info [&::-moz-progress-bar]:bg-info",
);

/** The state's second line: what is pending, what has just arrived. */
export const cardAnnotations = cva("cannotations flex items-center gap-2", {
  variants: { dense: { true: "mt-1", false: "mt-2 flex-wrap" } },
  defaultVariants: { dense: false },
});

/** The mark a medium that has just arrived wears. */
export const cardFreshTag = cva(
  "freshtag flex-[0_0_auto] text-1 font-bold py-1 px-4 rounded-full text-primary-foreground bg-primary whitespace-nowrap",
);

/**
 * A FOLDER, in a poster's footprint: what a card wears when no medium stands
 * behind it. It promises the folder's own actions and nothing a sheet could show.
 */
export const cardFolder = cva(
  "folder w-[58px] [align-self:start] [justify-self:start] mt-4 mr-0 mb-4 ml-4 aspect-[2/3] rounded-3 flex-none grid " +
    "place-content-center gap-2 border border-dashed border-border bg-muted text-muted-foreground p-0 " +
    "[&_svg]:w-[22px] [&_svg]:h-[22px] [&_svg]:mx-auto [&_svg]:my-0",
);

/** The word under a folder's icon. */
export const cardFolderLabel = cva("dlabel text-1 font-semibold tracking-[0.02em] uppercase");

/**
 * The progress strip: its own full-width line under the top (R2).
 *
 * IT STANDS AT THE COLUMN'S BOTTOM (`mt-auto`), not under whatever the top happens to hold: a card is
 * at least as tall as its poster or folder (126 px), and a card with no foot and no sub-line — « En
 * vol » of a release dropped by hand — left the difference as an empty band UNDER the ladder (row
 * 147). The spare height now stands between the top and the strip, where it reads as the card's air
 * and not as something missing.
 *
 * ONE COLUMN PER CELL, and the count is the caller's: each count is written
 * out whole so the stylesheet carries it. Five is the default and draws what a
 * strip always drew.
 */
export const cardStrip = cva(
  "strip grid gap-0",
  {
    variants: {
      // INSIDE A ROW (`cardStripRow`) the row draws the rule and the margin, and the strip takes what
      // the figure beside it leaves. A PROPERTY A VARIANT CHANGES IS NOT IN THE BASE (`../cva.ts`).
      inRow: {
        true: "flex-1 min-w-0",
        false: "mt-auto pt-4 border-t border-border",
      },
      cells: {
        2: "grid-cols-[repeat(2,minmax(0,1fr))]",
        3: "grid-cols-[repeat(3,minmax(0,1fr))]",
        4: "grid-cols-[repeat(4,minmax(0,1fr))]",
        5: "grid-cols-[repeat(5,minmax(0,1fr))]",
        6: "grid-cols-[repeat(6,minmax(0,1fr))]",
        7: "grid-cols-[repeat(7,minmax(0,1fr))]",
        8: "grid-cols-[repeat(8,minmax(0,1fr))]",
        9: "grid-cols-[repeat(9,minmax(0,1fr))]",
        10: "grid-cols-[repeat(10,minmax(0,1fr))]",
      },
    },
    defaultVariants: { cells: 5, inRow: false },
  },
);

/**
 * The strip with the ladder's figure at its right end (« étape 5 sur 8 »), on one line.
 *
 * THE FIGURE COUNTS THE STRIP, SO IT STANDS BY IT (row 867, R47): beside the chip, the longer rung
 * names and « étape » pushed the chip to a second line, the card grew by 16 px and its poster lost
 * 44 % of its artwork (bound 40 %). The strip's row already exists, so the figure costs no height.
 * It stands at the column's bottom as the strip alone does, under the same rule.
 */
export const cardStripRow = cva("striprow relative flex items-center gap-3 " +
  // THE FIGURE NEVER WRAPS NOR SHRINKS: the dots give way, down to the narrowest phone (320 px).
  "[&>.frac]:flex-none [&>.frac]:whitespace-nowrap", {
  variants: { dense: { true: "mt-1 pt-2", false: "mt-auto pt-4 border-t border-border" } },
  defaultVariants: { dense: false },
});

/**
 * One step of the strip, joined to the step before it by a line that is
 * coloured once the journey has passed through.
 */
export const stripStep = cva(
  "st flex flex-col items-center gap-2 relative min-w-0 before:content-[''] before:absolute " +
    "before:top-[4px] before:left-[-50%] before:w-full before:h-[1px] first:before:hidden",
  {
    variants: {
      state: {
        done: "done before:bg-success",
        now: "now before:bg-success",
        blocked: "blocked before:bg-border",
        pending: "before:bg-border",
        waiting: "waiting before:bg-success",
        asks: "asks before:bg-success",
        aside: "aside before:bg-border",
        skipped: "skipped before:bg-border",
      },
    },
    defaultVariants: { state: "pending" },
  },
);

/**
 * A step's dot, in the colour of where the journey stands.
 *
 * IT LEADS WITH A UTILITY, AND THE CALL SITE WRITES `d` BESIDE IT. A one-letter
 * identity collides across contexts — the live strip's dot claims the same
 * letter — so this factory claims no anchor of its own.
 */
export const stripDot = cva("w-[9px] h-[9px] rounded-full z-1", {
  variants: {
    state: {
      done: "bg-success",
      now: "bg-primary [box-shadow:0_0_0_3px_color-mix(in_oklab,var(--color-primary)_25%,transparent)]",
      blocked: "bg-danger",
      pending: "bg-border",
      // A WAIT IS NO TROUBLE: the running step's colour, without its halo. Its former pink read as a stop beside the red
      // one, and is kept for a step that asks somebody something.
      waiting: "bg-primary",
      asks: "bg-waiting",
      aside: "bg-neutral-signal",
      skipped: "bg-transparent [box-shadow:inset_0_0_0_1px_var(--color-border)]",
    },
  },
  defaultVariants: { state: "pending" },
});

/**
 * A step's label, on one line. It leads with a utility and the call site writes
 * `l` beside it, for the reason `stripDot()` gives.
 */
export const stripLabel = cva(
  "text-1 text-muted-foreground whitespace-nowrap overflow-hidden text-ellipsis max-w-full",
);
