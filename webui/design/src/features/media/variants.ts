// THE MEDIA SHEET — ONE TEMPLATE FOR EVERY MEDIUM, as typed variants.
//
// The SEASON TREE is here too — the episode rows, the matrix of cells and the
// legend. An episode's state is a variant, and its token stays in the class
// beside the identity class, which stays at the front: rules select `ep` (R3)
// and the audit reads a block's first class (`noinfo`, R13).
import { cva } from "../../ui/cva";

/**
 * The hero's wrapper.
 *
 * The negative top margin cancels the body's own padding so the image touches
 * the bar. WITHOUT AN IMAGE the same pull would glue the title to it, which is
 * why the `poster: false` variant restores the breathing room.
 *
 * `overflow-x: clip`, not `hidden`: forbid overflow without creating a scroll
 * container — an animation must never be able to push the page sideways.
 */
export const heroWrap = cva(
  // ON A DESKTOP the picture, the title and the poster share one cell: a title too long for the picture grows the cell.
  "herowrap relative -mt-5 -mx-7 mb-0 isolate overflow-x-clip desk:grid desk:grid-cols-[minmax(0,1fr)] desk:-mx-9", {
  variants: { poster: { true: "", false: "noposter pt-8 desk:pt-0" } },
  // A DEFAULT, BECAUSE `VariantProps` MAKES THE PROP OPTIONAL. A call that
  // forgets it type-checks; `true` is the shape a sheet has when it has an
  // image, which is the case the layout was drawn for.
  defaultVariants: { poster: true },
});

/**
 * The hero's image.
 *
 * Without a poster it collapses to a 72px band carrying a brand gradient, so
 * the template does not change — only the content does.
 */
export const heroImage = cva(
  // `motion-safe:`, NOT a bare `animate-*`. The residue rule this variant
  // shadows sits inside `@media (prefers-reduced-motion: no-preference)`, so
  // under `reduce` the residue drops out and an unconditional utility kept
  // animating — the hero entrance ran for a reader who asked for no motion,
  // against invariant 14. Found by widening R80 to measure both motion
  // preferences; under `no-preference` the two sides agreed exactly, which is
  // why nothing else saw it.
  // THE ENTRY HAS ONE OWNER, AND IT IS THE VIEW TRANSITION (steward's bench,
  // 2026-08-31). `animate-hero-in` was here as well, and the two produced a
  // flash the operator read as a bug: the transition drew the hero full for
  // 315ms, then it ENDED and the real element resumed with `heroin` at
  // currentTime 0 — opacity to zero in one frame — and replayed the entry
  // over 450ms. Appear, flash, reappear.
  //
  // The mechanism is general and it is why this is a class of defect rather
  // than one bug: CSS animations on a tree mounted under
  // `startViewTransition` do not START until the transition finishes —
  // rendering is frozen for the capture — so ANY element-side entry
  // animation on a surface reached by transition replays afterwards, over a
  // snapshot that already showed the final state. `:active-view-transition`
  // cannot guard it either: by the time the animation starts, the transition
  // is over and the selector no longer matches.
  //
  // On a cold load there is no transition and the hero simply appears, as
  // every other element on a cold load does. An entry conditioned on that
  // arrival would be new design and is not invented here.
  // `isolate`: the cover and the melt (z-index 1 and 2) stack inside the banner, under the title
  // that follows it, and not against the title.
  "herobg relative isolate bg-muted " +
    // THE VERTICAL POSTER is the tiles' `PosterArtwork` (row 641), and the wide visual lies over it (`heroWide`):
    // both pictures, and the poster's fallback, fill the banner from the same 16%.
    "[&>img]:absolute [&>img]:inset-0 [&>img]:w-full [&>img]:h-full [&>img]:object-cover " +
    "[&>img]:[object-position:center_16%] [&>.pfall]:absolute [&>.pfall]:inset-0 [&>.pfall]:text-[64px] " +
    // THE FALLBACK'S ICON, centred behind the initials. The tile's watermark bleeds out of a corner
    // (`bottom-[-14%] right-[-11%]`, 66 % of the box), which at banner scale is a shape cut off by the edges.
    "[&>.pfall_svg]:bottom-auto [&>.pfall_svg]:right-auto [&>.pfall_svg]:top-1/2 [&>.pfall_svg]:left-1/2 " +
    "[&>.pfall_svg]:w-[132px] [&>.pfall_svg]:h-[132px] [&>.pfall_svg]:[translate:-50%_-50%] " +
    // THE MELT: the image gives itself fully at the top, then dissolves into
    // the body colour. No edge, no seam — that is the whole effect.
    //
    // THE GRADIENT IS ONE LITERAL, however long, AND IT HAS TO BE. Split
    // across `+` concatenation, no single string held the whole class name and
    // TAILWIND'S SCANNER NEVER SAW IT — the `::after` came out with no
    // background at all. It was caught by reading
    // `getComputedStyle(bg, '::after')`. A gate proves what it reads.
    "after:content-[''] after:absolute after:inset-0 after:z-[2] " +
    "after:[background:linear-gradient(to_bottom,transparent_0%,transparent_34%,color-mix(in_oklab,var(--color-background)_45%,transparent)_66%,color-mix(in_oklab,var(--color-background)_88%,transparent)_87%,var(--color-background)_100%)] " +
    // ON A DESKTOP: one height, picture or none, so nothing moves when it arrives; the picture stands at the right,
    // no wider than it stays sharp, and melts into the page at its left and at its foot.
    "desk:[grid-area:1/1] desk:self-start desk:h-[clamp(300px,42dvh,460px)] desk:min-h-0 " +
    "desk:[&>img]:left-auto desk:[&>img]:w-[min(100%,1180px)] desk:[&>span]:left-auto desk:[&>span]:w-[min(100%,1180px)] " +
    "desk:[&>.pfall]:left-auto desk:[&>.pfall]:w-[min(100%,1180px)] " +
    "desk:after:[background:linear-gradient(to_right,var(--color-background)_max(0px,calc(100%_-_1180px)),color-mix(in_oklab,var(--color-background)_72%,transparent)_max(38%,calc(100%_-_900px)),transparent_86%),linear-gradient(to_bottom,transparent_45%,color-mix(in_oklab,var(--color-background)_70%,transparent)_80%,var(--color-background)_100%)]",
  {
    variants: {
      poster: {
        true: "h-[min(46dvh,400px)] min-h-[268px]",
        false:
          // One literal, for the reason written at the melt above.
          "h-[72px] min-h-0 [background-image:linear-gradient(160deg,color-mix(in_oklab,var(--color-primary)_45%,var(--color-background)),var(--color-card)_58%,var(--color-muted))]",
      },
    },
    // A DEFAULT, AND HERE IT IS THE ONE THAT MATTERS. Height lives ONLY in the
    // variant, so a call that omits the prop type-checks and emits no height
    // at all — the hero collapses to nothing and the melt has no image to melt
    // from. `VariantProps` cannot ask for it; this can.
    defaultVariants: { poster: true },
  },
);

/**
 * The wide picture, over the poster it takes the place of.
 *
 * ONE LAYER OVER THE OTHER, and only this one's opacity moves: the poster stays whole under it, so the banner is covered
 * at every frame of the change. Above the poster's own arrival cover (`styles/base.css`, the same rank and before it in
 * the tree), under the melt. Where movement is refused it stands at once.
 */
export const heroWide = cva("absolute inset-0 z-[1] [&>img]:w-full [&>img]:h-full [&>img]:object-cover [&>img]:[object-position:center_16%]", {
  variants: { fades: { true: "motion-safe:animate-artwork-fade", false: "" } },
  defaultVariants: { fades: false },
});

/**
 * The hero's text block.
 *
 * The title OVERLAPS the end of the melt: it belongs to the image as much as
 * to the body, and that is what stitches the two together.
 */
export const heroText = cva(
  "hero relative isolate -mt-[62px] py-0 px-7 " +
    // ON A DESKTOP it stands at the picture's foot, to the right of the poster.
    "desk:[grid-area:1/1] desk:self-end desk:min-w-0 desk:mt-0 desk:pl-[calc(var(--sheet-poster)_+_54px)] desk:pr-9",
);

/**
 * The poster a desktop shows on the banner, over its foot. Its width is the sheet's (`sheetBody`), which the trailer's
 * place reads too, to start beside it.
 */
export const heroPoster = cva(
  "herocover relative [grid-area:1/1] self-end justify-self-start ml-9 -mb-[40px] w-[var(--sheet-poster)] " +
    "aspect-[2/3] overflow-hidden rounded-3 bg-muted shadow-[var(--mq-shadow-card)] " +
    "[&>img]:w-full [&>img]:h-full [&>img]:object-cover [&>.pfall]:absolute [&>.pfall]:inset-0",
);

/**
 * The medium's title.
 *
 * PROPOSAL, pending the operator's choice B (row 576): the melt alone leaves the
 * art a poster prints in its lower third readable BEHIND the title (« WEDNESDAY
 * 8/7PM » on The Cosby Mysteries), and the halo in the body colour does not hide
 * it. `before:` is a scrim behind THIS block only — the body colour, soft at its
 * top and bottom edges so it has no seam, full width of the text block — drawn
 * under the glyphs (`-z-10` inside `heroText`'s own stacking context, `isolate`)
 * and over the melt, which is left as validated. THE COST, for the operator to
 * weigh: on every poster the scrim also washes out the art directly behind the
 * title (visible on a poster with nothing printed low, such as Marjorie Prime).
 *
 * The title's box is as wide as the hero (`-mx-7 px-7`, the text keeps the hero text's
 * padding) so the scrim fills it with `inset-x-0`: a pseudo-element reaching past the
 * box would count in the title's `scrollWidth`, as a
 * truncated title does.
 */
export const heroTitle = cva(
  "ht relative my-0 -mx-7 px-7 text-8 font-semibold leading-[1.12] tracking-[-0.025em] text-balance " +
    "[text-shadow:0_2px_14px_color-mix(in_oklab,var(--color-background)_70%,transparent)] " +
    "before:content-[''] before:absolute before:-z-10 before:inset-x-0 before:-top-9 before:-bottom-9 " +
    // One literal, for the reason written at the melt above.
    "before:[background:linear-gradient(to_bottom,transparent,color-mix(in_oklab,var(--color-background)_60%,transparent)_24%,color-mix(in_oklab,var(--color-background)_88%,transparent)_40%,color-mix(in_oklab,var(--color-background)_90%,transparent)_74%,transparent)] " +
    // ON A DESKTOP the picture's own melt carries the title, which needs no scrim.
    "desk:mx-0 desk:px-0 desk:text-[40px] desk:[overflow-wrap:anywhere] desk:before:hidden",
);

/** The line of facts under the title. */
export const heroMeta = cva("hm mt-3 mx-0 mb-0 text-3 text-muted-foreground leading-[1.55]");

/** A note beside the facts, in the brand colour. */
export const heroNote = cva("hn inline-flex items-center gap-2 mt-3 text-3 font-bold text-primary-text");

/**
 * The cast carousel.
 *
 * `touch-pan-x touch-pan-y` — and BOTH axes on purpose. `pan-x` alone forbids
 * vertical panning, so a finger resting on the carousel could no longer scroll
 * the sheet, which is exasperating. Let the browser decide from the gesture's
 * direction. COMPOSITOR-FACING: load-bearing, not cosmetic.
 */
// `!`: the unlayered `* { scrollbar-width: thin }` beats any layered utility (B-336).
export const castList = cva(
  "cast flex gap-4 overflow-x-auto [scrollbar-width:none]! [&::-webkit-scrollbar]:hidden " +
    "touch-pan-x touch-pan-y pb-1 " +
    // ON A DESKTOP THE CAST WRAPS (row 786 j): a pointer has no swipe, the scrollbar is hidden, and the row was cut
    // at the column's edge with no way to reach the rest. Wrapped, every member is on the page.
    "desk:flex-wrap",
);

/**
 * A fact's row whose values lead to pages: its links are 44px tall and stacked, so the row adds no room of its own.
 */
export const linkRow = cva("items-center py-0!");

/** Those links, on one right edge: the row's own rule for its last span would centre them. */
export const linkNames = cva("flex flex-col! items-end! gap-0!");

/** One member of the cast. */
export const castFigure = cva("flex-none w-[74px] m-0");

/** Their portrait, or their initials when there is none. */
export const castPortrait = cva(
  "ca w-[74px] h-[74px] rounded-full bg-muted grid place-items-center font-mono " +
    "text-7 font-semibold text-muted-foreground overflow-hidden " +
    "[&_img]:w-full [&_img]:h-full [&_img]:object-cover [&_img]:block",
);

/**
 * Their name and their role, whole: each wraps rather than being cut (§ 12). HYPHENATED, never broken anywhere:
 * in a figure this narrow a long surname lost its last letter to the next line (preprod reading, 2026-12-26).
 * The document says its language, so the browser breaks on a syllable and leaves two letters at least.
 */
export const castCaption = cva(
  "mt-3 text-2 leading-[1.35] hyphens-auto [hyphenate-limit-chars:6_3_2] [overflow-wrap:break-word] " +
    "[&_b]:block [&_b]:font-semibold [&_span]:block [&_span]:text-muted-foreground",
);

/** The trailer's row. THE DESTINATION IS INFORMATION: this control LEAVES the application. */
export const trailerRow = cva(
  "trailer flex items-center gap-5 w-full border border-border bg-card rounded-3 " +
    "py-5 px-6 text-4 font-semibold text-left " +
    // DESCENDANT, not child: the prototype wrote `.trailer small`, and
    // `[&>small]` matched nothing — the row came up 4.4px short.
    "[&_small]:block [&_small]:text-2 [&_small]:font-normal [&_small]:text-muted-foreground [&_small]:mt-1",
);

/** Its play mark. */
export const trailerPlay = cva(
  "pl flex-none w-[30px] h-[30px] rounded-full bg-primary text-primary-foreground grid place-items-center",
);

/** Where the trailer comes from, at the row's end: a neutral chip. */
export const trailerSourcePlace = cva("tsrc flex-none ml-auto");

/**
 * « Récupérer cette saison » — the verb a season with a hole carries (B-301).
 *
 * PLACEMENT ONLY. The button itself wears `sact`, the class every other action
 * in a panel wears, so it is painted by the same rules and dies when they do.
 * What is added here is the gap separating it from the episode grid above it,
 * and nothing outside the scale (invariant 3).
 *
 * It is drawn ONLY on a season the interface has just said is short, so it never
 * offers to take what is already held.
 */
export const seasonGrabSpacing = cva("mt-4 mb-1");

/**
 * A season act whose ask is IN FLIGHT, drawn as taken.
 *
 * The look is the controls' own disabled one, keyed on `aria-busy` rather than
 * `disabled`: a disabled button drops the focus it holds, where this one keeps
 * it and answers a second press with silence (NE-DOIT-PAS-3). Its text does not
 * change.
 */
export const seasonGrabTaken = cva("aria-busy:opacity-50");

/** A season act's room while it is held back for a moment: it takes its height and shows nothing. */
export const seasonGrabPlace = cva("invisible");

/**
 * What a season has ANNOUNCED and not yet aired: information, never a shortfall.
 *
 * NOT THE SHORTFALL CHIP. An episode that has not aired cannot be held, so it is
 * not missing, and wearing the warning chip would read one fact as the other. The muted tone is the one the date a season
 * airs on already wears, because it is the same kind of fact: when something
 * comes out. It offers nothing to press.
 *
 * NO HORIZONTAL PADDING: it is TEXT, not a chip. On a phone the summary wraps and the mark falls on
 * a line of its own, where a side padding pushed its first letter right of the chevron and of
 * every line under the row (« Manquants… », the episode panel) — misaligned at 390 px.
 */
export const upcomingMark = cva("inline-flex items-center py-1 text-1 text-muted-foreground");

/** The step a season stands at beside two figures: in the sentence's case, so that both hold on one line of a phone. */
export const besideFiguresMark = cva("inline-flex items-center py-1 text-1 text-muted-foreground normal-case [letter-spacing:normal]");

/**
 * The held episodes a season's catalogue does not list, said under its row (§ 1.10).
 *
 * A LINE OF ITS OWN, at the end of the summary: `basis-full` carries it under
 * the row's head, and in the summary it stays drawn while the season is folded
 * — a complete season is folded, and it is the one that hides them. The muted
 * tone and no chip: it is said without judgement, and it offers nothing to
 * press. Its case and weight are the sentence's, not the summary's capitals.
 * It starts where « Saison n » starts, past the chevron (20px) and its gap.
 */
export const offCatalogueMark = cva(
  "basis-full ps-[calc(20px+var(--spacing-4))] text-1 font-normal normal-case [letter-spacing:normal] " +
    "text-muted-foreground",
);

// ── The season tree ─────────────────────────────────────────────────────────

/**
 * A mark that leads a season's count in its row's head — a live recovery's chip and the rung
 * its card stands on. A layout, not a look: the chip inside is the design system's own.
 *
 * IT LEADS THE COUNT: the disclosure orders it before the fraction (`data-before-count`), so
 * « 0/14 » keeps the column every season's count stands in. Where the row is too narrow to hold
 * it beside the count and the shortfall — the follow panel, a phone — it takes a line of its own
 * under the head, starting where « Saison n » starts, rather than pushing the shortfall onto one.
 */
export const seasonLeadMark = cva(
  "inline-flex items-center gap-4 @max-[560px]/season:order-2 @max-[560px]/season:basis-full " +
    "@max-[560px]/season:ps-[calc(20px+var(--spacing-4))]",
);

/** The season's fraction, at the end of its summary. */
export const seasonFraction = cva(
  "sfr ml-auto [font-family:ui-monospace,SFMono-Regular,Menlo,monospace] text-3 font-semibold " +
    "text-foreground [font-variant-numeric:tabular-nums] normal-case [letter-spacing:normal]",
);

/**
 * Which episodes are missing, in words, before the list.
 *
 * The question an incomplete sheet answers is « which ones », not « how many ».
 */
export const missingList = cva(
  "missing [margin:var(--spacing-4)_0_0] text-3 font-semibold text-warning-text [font-variant-numeric:tabular-nums]",
);

/** Where an empty place of the sheet sits: a step below what precedes it. */
export const noInfoPlace = cva("mt-4");

/**
 * A place still waiting for its read: a skeleton line in the frame the answer
 * will take. It is not an empty place — the empty ones draw `NoInfo`.
 */
export const noInfo = cva(
  "noinfo [margin:0_0_var(--spacing-2)] text-3 text-muted-foreground " +
    "[border:1px_dashed_var(--color-border)] rounded-3 [padding:var(--spacing-5)_var(--spacing-5)]",
);

/**
 * One episode row: a 6px dot and the number in the state's tone, the title
 * neutral — it is what one reads first — and the date.
 */
export const episodeRow = cva(
  "eprow relative flex items-baseline gap-4 py-4 px-[0] [border-bottom:1px_solid_var(--color-border)] " +
    // A ROW THAT OPENS ITS PANEL is a finger high.
    "has-[button]:min-h-[44px] has-[button]:items-center last:[border-bottom:0] text-3",
  {
    variants: {
      state: {
        not_held: "not_held",
        unverified: "unverified",
        announced: "announced",
        pending: "pending",
        to_grab: "to_grab",
        acquiring: "acquiring",
        kept: "kept",
        in_library: "in_library",
      },
    },
  },
);

/** Where the season list sits under the facts: a step below them. */
export const seasonListPlace = cva("mt-5");

/** The row's episode number, in the state's tone — a LABEL, so `to_grab` takes the tone's text colour. */
export const episodeNumber = cva(
  "en flex-[0_0_auto] [font-family:ui-monospace,Menlo,monospace] text-2 font-semibold min-w-[34px]",
  {
    variants: {
      state: {
        not_held: "text-muted-foreground",
        unverified: "text-muted-foreground",
        announced: "text-upcoming-text",
        pending: "text-waiting-text",
        to_grab: "text-warning-text",
        acquiring: "text-info-text",
        kept: "text-muted-foreground",
        in_library: "text-success-text",
      },
    },
  },
);

/**
 * The row's title, WHOLE: a long one wraps under itself, never ellipsised —
 * « Les aventures de Tintin »'s titles were cut at 320 px (§ 12: the layout
 * changes, the text is never cut).
 */
export const episodeTitle = cva("et min-w-[0] flex-1 [overflow-wrap:anywhere]");

/**
 * The row's air date and state. `untitled` is a row with no title: the title's
 * `flex-1` is what pushes the date to the right edge, so without it the date
 * takes the edge itself and stays aligned with the titled rows of the season.
 */
export const episodeDate = cva("ed flex-[0_0_auto] text-2 text-muted-foreground [font-variant-numeric:tabular-nums]", {
  variants: { untitled: { true: "ml-auto" } },
});

/** The matrix of cells, when a season has numbers and no titles. */
export const episodeSet = cva("eps flex flex-wrap gap-2 mt-4");

/**
 * One cell of the matrix: 31 x 27, radius 5, mono 11 semibold, the tone at 20%.
 *
 * The border is in every branch and never in the base: with no class merging, a
 * base border and a branch border resolve by stylesheet order, not by intent.
 */
export const episodeCell = cva(
  "ep grid place-items-center w-[calc(31*var(--text-unit))] h-[calc(27*var(--text-unit))] rounded-2 " +
    "[font-family:ui-monospace,SFMono-Regular,Menlo,monospace] text-2 font-semibold cursor-pointer",
  {
    variants: {
      state: {
        not_held: "not_held [border:1px_dashed_var(--color-border)] [background:transparent] text-muted-foreground",
        unverified: "unverified [border:1px_dashed_var(--color-border)] [background:transparent] text-muted-foreground",
        announced: "announced [border:0] [background:color-mix(in_oklab,var(--color-upcoming)_20%,transparent)] text-upcoming-text",
        pending: "pending [border:0] [background:color-mix(in_oklab,var(--color-waiting)_20%,transparent)] text-waiting-text",
        to_grab: "to_grab [border:0] [background:color-mix(in_oklab,var(--color-warning)_20%,transparent)] text-warning-text",
        acquiring: "acquiring [border:0] [background:color-mix(in_oklab,var(--color-info)_20%,transparent)] text-info-text",
        kept: "kept [border:0] [background:color-mix(in_oklab,var(--color-neutral-signal)_20%,transparent)] text-muted-foreground",
        in_library: "in_library [border:0] [background:color-mix(in_oklab,var(--color-success)_20%,transparent)] text-success-text",
      },
    },
  },
);

/** An episode's state, as the matrix, the rows and the legend all name it. */
export type EpisodeState = "not_held" | "unverified" | "announced" | "pending" | "to_grab" | "acquiring" | "kept" | "in_library";

/** A section heading of the sheet, a step above what it names. */
export const sheetHeadingPlace = cva("mb-3");

/** A panel of the sheet, a step above the next. */
export const sheetPanelPlace = cva("mb-5");

/** The synopsis, as the sheet reads it. */
/** What the medium tells. A READING WIDTH on a wide desktop: its column takes the page's room, a line of text does not. */
export const synopsisText = cva("m-0 max-w-[var(--tm-column-w)] text-3 leading-[1.55] text-muted-foreground");

/** Who rates, beside the rating: quieter than the figure. */
export const ratingSource = cva("font-normal text-muted-foreground");

/**
 * A part of the sheet laid out once what stands above it has its size: its children are the body's own, or take no room.
 */
export const sheetPart = cva("", { variants: { waits: { true: "hidden", false: "contents" } }, defaultVariants: { waits: false } });

/** The lines standing for a part of the sheet still being read. */
export const sheetWaits = cva("flex flex-col gap-4");

// ── The desktop's sheet: two columns under the banner ───────────────────────
// Every wrapper below generates NO BOX on a phone: what it holds stays the body's own, in the phone's order.

/** The sheet's body on a desktop: wider than the reading column, and the poster's width. */
export const sheetBody = cva("desk:w-full desk:max-w-[1680px]! desk:px-9 desk:[--sheet-poster:clamp(140px,17cqw,196px)]");

/** The two columns: the story, then the acts and what is known. */
export const sheetColumns = cva(
  "contents desk:grid desk:grid-cols-[minmax(0,1fr)_clamp(280px,34cqw,420px)] desk:items-start desk:gap-x-9",
);

/** One of the two columns. */
export const sheetColumn = cva("contents desk:flex desk:flex-col desk:gap-7 desk:min-w-0");

/**
 * The trailer's place: beside the poster that overlaps the banner's foot, and as tall as the overlap at least. Where
 * the column beside the poster is too narrow to read it (a 1024 px window), it takes the column, under the overlap.
 */
export const trailerPlace = cva(
  "contents desk:flex desk:flex-col desk:gap-7 desk:min-h-[40px] desk:max-w-[460px] desk:ml-[calc(var(--sheet-poster)_+_30px)] " +
    "desk:@max-[56rem]/port:ml-0 desk:@max-[56rem]/port:mt-[40px]",
);

/**
 * The acts at the head of the second column: nothing stands above them to be set apart from.
 * WITH NO ACT FOR THIS ACCOUNT, the place is not drawn: its rule stood alone at the foot of the sheet.
 */
export const sheetActsPlace = cva("not-has-[>*]:hidden desk:mt-0 desk:pt-0 desk:border-t-0");
