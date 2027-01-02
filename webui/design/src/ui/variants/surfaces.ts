// WHAT A SURFACE SAYS ABOUT ITSELF — its state, its facts, its emptiness, its
// failure to load.
//
// ONE OF THE THREE FILES `ui/variants.ts` RE-EXPORTS. They were one module
// until it reached 518 lines against a ceiling of 400 (invariant 6). The split
// follows a SUBJECT, and the barrel keeps every call site unchanged.
import { CURRENT_PLACE } from "./controls";
import { cva } from "../cva";

/**
 * The status dot — it qualifies what follows it.
 *
 * The tone class is kept beside the utility on purpose: it is the name the
 * interface uses for that state, and several readers still spell it that way.
 *
 * NAMED `statusDot` RATHER THAN AFTER ITS CLASS: the class is `pip`, and that
 * word is on the engine's declared French-debt list, reserved to the file that
 * dies at L13. A class name in markup is one thing; an exported identifier is
 * another, and the guard is right to keep them apart.
 */
export const statusDot = cva("pip w-[8px] h-[8px] rounded-full flex-none", {
  variants: {
    tone: {
      warning: "warning bg-warning",
      danger: "danger bg-danger",
      info: "info bg-info",
      waiting: "waiting bg-waiting",
      success: "success bg-success",
      neutral: "neutral bg-neutral-signal",
      upcoming: "upcoming bg-upcoming",
      // A STATE NOT YET KNOWN IS A DASHED GHOST, as the legend's swatch draws it (`legend.ts`).
      unknown: "unknown [border:1px_dashed_var(--color-border)] [background:transparent]",
    },
  },
  // A DEFAULT, BECAUSE `VariantProps` MAKES THE PROP OPTIONAL. Without one,
  // `statusDot()` type-checks and emits no `bg-*` at all — a dot with a size
  // and no colour, which renders as nothing and compiles as correct. Neutral
  // is the honest default: a state nobody named is not a warning.
  defaultVariants: { tone: "neutral" },
});

/** A tone a status dot may carry. */
export type StatusTone = NonNullable<NonNullable<Parameters<typeof statusDot>[0]>["tone"]>;

/**
 * The chip — a short state in a tinted pill, led by a dot in its own colour.
 *
 * EXACT anatomy of the shipped Chip component: 11px semibold, pill radius, a 6px
 * dot in the tone colour, the ground tinted at 20%. A chip without its dot, or
 * at another size, is drift — not a variant.
 *
 * THE COLOURS GO THROUGH TWO CUSTOM PROPERTIES WITH A FALLBACK, and that is not
 * decoration. A tone must override the neutral tint, and Tailwind orders two
 * utilities setting the same property by their NAME: a danger ground sorts
 * before the muted one and would lose to it. A tone therefore sets
 * `--chip-background` and `--chip-foreground`, which nothing else sets, and the
 * base reads them with the neutral colours as the fallback — so the base alone
 * is the neutral chip, and a tone always wins.
 *
 * EVERY TONE IS ONE STRING LITERAL, however long: Tailwind's scanner reads
 * whole literals.
 */
export const chip = cva(
  "chip inline-flex items-center gap-2 whitespace-nowrap rounded-full py-1 px-3 text-2 font-semibold " +
    "leading-[calc(15*var(--text-unit))] [background:var(--chip-background,var(--color-muted))] " +
    "[color:var(--chip-foreground,var(--color-muted-foreground))] " +
    "before:content-[''] before:flex-none before:w-[6px] before:h-[6px] before:rounded-full before:bg-current",
  {
    variants: {
      tone: {
        warning:
          "warning [--chip-background:color-mix(in_oklab,var(--color-warning)_20%,transparent)] [--chip-foreground:var(--color-warning-text)]",
        success:
          "success [--chip-background:color-mix(in_oklab,var(--color-success)_20%,transparent)] [--chip-foreground:var(--color-success-text)]",
        danger:
          "danger [--chip-background:color-mix(in_oklab,var(--color-danger)_20%,transparent)] [--chip-foreground:var(--color-danger-text)]",
        info:
          "info [--chip-background:color-mix(in_oklab,var(--color-info)_20%,transparent)] [--chip-foreground:var(--color-info-text)]",
        waiting:
          "waiting [--chip-background:color-mix(in_oklab,var(--color-waiting)_20%,transparent)] [--chip-foreground:var(--color-waiting-text)]",
        upcoming:
          "upcoming [--chip-background:color-mix(in_oklab,var(--color-upcoming)_20%,transparent)] [--chip-foreground:var(--color-upcoming-text)]",
        neutral: "neutral",
      },
      // A CHIP THAT MAY WRAP, for a state said in a sentence (a passage's late failure with its hour, row 906): at
      // 320px it would be cut on one line. It wraps inside its row with corners a two-line chip can carry; the
      // `.chip` in the selector outweighs the base's `whitespace-nowrap` and `rounded-full`, whatever their order.
      wraps: { true: "[&.chip]:whitespace-normal [&.chip]:rounded-3 [&.chip]:text-left", false: "" },
    },
    defaultVariants: { wraps: false },
  },
);

/** A tone a chip may carry. */
export type ChipTone = NonNullable<NonNullable<Parameters<typeof chip>[0]>["tone"]>;

/**
 * A card's poster frame: out of flow, its artwork fills it and contributes no
 * width, so the card's height decides it through the poster's ratio.
 *
 * IT LEADS WITH A UTILITY, AND THE CALL SITE WRITES `poster` BESIDE IT, which is
 * the one departure from « the class name at the front ». The residue's poster
 * rule is grouped with the long-press refusal, whose `-webkit-touch-callout`
 * Chrome does not compute: an anchored pair would read nothing on either side
 * and could only ever fail. The declarations below are the rules' own.
 *
 * The long press is refused here and nowhere wider: held on a picture, a phone
 * offers to copy or save it, and that menu REPLACES ours.
 */
export const posterFrame = cva(
  "self-stretch relative w-[84px] bg-muted overflow-hidden text-[14px] p-0 [border:0] " +
    "select-none [-webkit-touch-callout:none] " +
    "[&>img]:absolute [&>img]:inset-0 [&>img]:grid [&>img]:place-items-center [&>img]:w-full " +
    "[&>img]:h-full [&>img]:object-cover [&>img]:overflow-hidden " +
    "[&>img]:[background:linear-gradient(to_bottom_right,color-mix(in_oklab,var(--color-primary)_50%,transparent),var(--color-card),var(--color-muted))] " +
    "[&>img]:[-webkit-user-drag:none] [&>img]:[-webkit-touch-callout:none] " +
    "[&>.pfall]:absolute [&>.pfall]:inset-0",
);

/**
 * A poster with no picture: an icon, faint, and the title's initial, or a name (a tracker's).
 *
 * A NAME IS READ WHOLE: a poster is 84 px wide and a monospaced letter takes near two thirds of its size, so a
 * long word is written smaller (`ui/poster.tsx` says which). It wraps between words; only one too long for the
 * smallest size is broken.
 */
export const posterFallback = cva(
  "pfall relative grid place-items-center w-full h-full object-cover overflow-hidden " +
    "[background:linear-gradient(to_bottom_right,color-mix(in_oklab,var(--color-primary)_50%,transparent),var(--color-card),var(--color-muted))] " +
    "[&_svg]:absolute [&_svg]:bottom-[-14%] [&_svg]:right-[-11%] [&_svg]:w-[66%] [&_svg]:h-[66%] " +
    "[&_svg]:text-foreground [&_svg]:opacity-5 " +
    "[&_b]:relative [&_b]:[font-family:ui-monospace,SFMono-Regular,Menlo,monospace] " +
    "[&_b]:font-semibold [&_b]:tracking-[-0.02em] " +
    "[&_b]:[color:color-mix(in_oklab,var(--color-muted-foreground)_90%,transparent)]",
  {
    variants: {
      word: {
        short: "[&_b]:text-[1em]",
        long: "[&_b]:text-[10px] [&_b]:text-center",
        longest: "[&_b]:text-[8px] [&_b]:text-center [&_b]:max-w-full [&_b]:[overflow-wrap:anywhere]",
      },
    },
    defaultVariants: { word: "short" },
  },
);

/** The poster in a panel's head: its own ratio, beside the title. */
export const sheetPoster = cva(
  "sheetposter flex-none w-[84px] aspect-[2/3] rounded-2 overflow-hidden text-8 bg-muted " +
    "select-none [-webkit-touch-callout:none] " +
    "[&_img]:w-full [&_img]:h-full [&_img]:object-cover [&_img]:block " +
    "[&_img]:[-webkit-user-drag:none] [&_img]:[-webkit-touch-callout:none]",
);

/** What stands in a panel head's poster for a folder nobody identified: the card's own folder. */
export const sheetPosterFolder = cva(
  "w-full h-full grid place-content-center gap-2 border border-dashed border-border bg-muted " +
    "text-muted-foreground [&_svg]:w-[22px] [&_svg]:h-[22px] [&_svg]:mx-auto [&_svg]:my-0",
);

/** An empty surface: it says WHY, and offers a way out. */
export const emptyNote = cva(
  "empty border border-dashed border-border rounded-3 py-8 px-7 text-center " +
    // ON A PAGE OF A DESKTOP, where the list starts and at a width one reads.
    "desk:[#view_&]:max-w-[560px] " +
    "text-3 text-muted-foreground leading-[1.5] " +
    // ITS BOLD IS ITS LEAD, WHEREVER IT SITS: every `b` inside the note — the
    // title, and a figure a sentence emphasises — is a block of its own.
    "[&_b]:block [&_b]:text-foreground [&_b]:text-4 [&_b]:mb-2",
);

/**
 * One line of a skeleton, standing where a sentence will go while its read is
 * in flight. The BOX is the variant's — a width that says roughly how long the
 * sentence will be, and a height that is the LINE's rather than the box's:
 * `--spacing-8` is 18 px, which is `--text-3` at the 1.55 the body sets, so the
 * blocks below a skeleton do not move when the sentence lands. The first
 * version stood 8 px tall and every block under it rose ten when the read
 * arrived — a layout shift a placeholder exists to prevent. The shimmer is
 * `skeleton()`'s, worn beside this.
 *
 * NEVER NARROWER THAN A WORD: its width is a share of its parent's, and a value's cell in a row of facts is as wide as
 * what it holds. The line was there and had no width at all.
 */
export const skeletonLine = cva("block h-8 min-w-[64px] rounded-2", {
  variants: {
    width: { full: "w-full", wide: "w-4/5", half: "w-1/2", short: "w-1/3" },
  },
  defaultVariants: { width: "wide" },
});

/** The placeholder that takes the room of what it holds: a control in it is never squeezed by the words beside it. */
export const awaitedRoom = cva("grid");

/**
 * A placeholder standing where content will land while its read is in flight.
 *
 * The SHIMMER is a designed motion, so it runs under `motion-safe:` (invariant
 * 14): a gradient four boxes wide, walked across the box. The SHAPE is the box
 * — a list card, a gallery cell, a row of a list, or the line `skeletonLine`
 * sizes — and each shape keeps the name the grids read.
 *
 * STILL, IT IS A FILL OF ITS OWN: the gradient stopped at its start showed the
 * card's colour alone, the ground it stands on, and with reduced motion a
 * placeholder could hardly be seen (dev, 2026-12-29).
 */
export const skeleton = cva(
  "sk [background-image:linear-gradient(90deg,var(--color-card)_25%,var(--color-muted)_50%,var(--color-card)_75%)] " +
    "[background-size:400%_100%] motion-safe:animate-shimmer " +
    "motion-reduce:[background-image:none] motion-reduce:bg-border",
  {
    variants: {
      shape: {
        card: "skcard h-[62px] rounded-2",
        tile: "tile aspect-[2/3] rounded-2",
        row: "row h-[62px] rounded-3",
        line: "rounded-2",
        // A row of a windowed list still being read: as high as the row that comes, so the list's length holds.
        awaitedCard: "h-[126px] rounded-3",
        awaitedTile: "h-[203px] rounded-2",
      },
    },
    defaultVariants: { shape: "line" },
  },
);

/**
 * The live strip: a pulsing dot and a sentence about what is happening now.
 *
 * Shared — Arrivées and Acquisition both draw one.
 */
export const liveStrip = cva(
  "live flex items-center gap-4 border border-border rounded-3 py-4 px-5 " +
    "text-2 text-muted-foreground bg-card",
  {
    variants: {
      // INLINE: the strip set in a row another control shares — the view switch's
      // — so its border and its ground drop and it takes the row's free room. Where
      // that room is short (a 320 px phone, a longer message) its sentence WRAPS
      // under itself: a text is never cut (§ 12), the row grows instead.
      inline: {
        true: "min-w-min flex-1 min-h-[44px] [border:0] bg-transparent py-2 px-0 text-left cursor-pointer [&>span:last-child]:min-w-min [&>span:last-child]:[overflow-wrap:break-word]",
        false: "",
      },
    },
    defaultVariants: { inline: false },
  },
);

/**
 * The strip's dot. Its pulse is declared in the base layer under a
 * reduced-motion guard — motion is a designed state, not a fallback.
 */
export const liveDot = cva("d w-[7px] h-[7px] rounded-full bg-info flex-none");

/**
 * The cross-reference note: « this medium is also … », with a link.
 *
 * A WRAPPING SENTENCE MUST NOT BE LAID OUT AS FLEX SIBLINGS. Each fragment
 * became its own column and the line read as three broken stacks. It is one
 * paragraph, `display: block`, with the link on its own row.
 */
export const crossReference = cva(
  "crossref block w-full leading-[1.45] border border-dashed border-border " +
    "bg-transparent text-muted-foreground text-3 text-left p-5 rounded-3",
);

/** The cross-reference's link, on its own row. */
export const crossReferenceLink = cva("block mt-3 text-primary-text font-semibold whitespace-nowrap");

/** A panel of facts. */
export const factsPanel = cva("panel border border-border bg-card rounded-3 py-1 px-5");

/**
 * One key/value row.
 *
 * `withPip` — a row whose DOT qualifies the STEP rather than the figure. The
 * two are different statements and both exist, so the descriptor names which.
 * The child combinator inside is not decoration: `span:first-child` also
 * matches the dot itself, which is the caption's own first child.
 *
 * `upcoming` — a value that has not happened yet is not a value: it reads as
 * an announcement, not as a measurement.
 */
export const keyValueRow = cva(
  "kv flex justify-between gap-6 py-4 px-0 border-b border-border text-3 last:border-b-0 " +
    "[&_span:first-child]:text-muted-foreground " +
    "[&_span:last-child]:flex [&_span:last-child]:items-center [&_span:last-child]:gap-3 " +
    // A CAPTION IS NOT CUT IN TWO by a long value beside it (« Sous- / titres »): it keeps its width, up to three
    // fifths of the row, past which it wraps as a sentence does.
    "[&>span:first-child:not(:last-child)]:shrink-0 [&>span:first-child:not(:last-child)]:max-w-[60%] " +
    // A VALUE IS NEVER CUT (§ 12): a release name has no space to break at, so it
    // breaks anywhere and the row grows, rather than running out of the panel.
    "[&>span:last-child]:min-w-0 [&>span:last-child]:[overflow-wrap:anywhere] " +
    // A WRAPPED VALUE STAYS AT THE RIGHT EDGE with its neighbours: once it wraps it fills the row, and
    // without these its lines would start beside the caption (review 1457 c1).
    // A sentence alone in its row has no caption to face: it starts where the captions do.
    "[&>span+span:last-child]:justify-end [&>span+span:last-child]:text-end " +
    // A VALUE STILL READ IS NO HIGHER THAN ITS CAPTION: the row does not move when it lands.
    // The line of placeholder alone (a span): the room held for a whole answer (`AwaitedRoom`) keeps its own height, or
    // the row grows when the answer lands and what stands under it slides from under the finger.
    "[&_span[data-skeleton]]:h-7",
  {
    variants: {
      withPip: {
        true: "withpip [&>span:first-child]:flex [&>span:first-child]:items-center [&>span:first-child]:gap-4",
        false: "",
      },
      upcoming: {
        // The weight and the colour live in both branches: a value that has
        // not happened yet reads as an announcement, and the one that has
        // reads as a measurement. Neither may be left to the generator.
        true: "upcoming [&_span:last-child]:font-normal [&_span:last-child]:text-muted-foreground",
        false: "[&_span:last-child]:font-semibold",
      },
    },
    defaultVariants: { withPip: false, upcoming: false },
  },
);

/**
 * A value joined by dots, held in one box so that it wraps as a text does inside the row's flex
 * value. Its box is no `span`: the row styles every `span` below it.
 */
export const keyValueName = cva("min-w-0");

/**
 * A block of facts inside a panel keeps its distance from what follows.
 *
 * `spacedAbove` — the same distance from what precedes, for a box that follows a chip: an inline
 * box carries no margin of its own, so nothing else would stand between the two.
 */
export const sheetFacts = cva("sheetfacts mb-7", {
  variants: { spacedAbove: { true: "mt-7", false: "" } },
  defaultVariants: { spacedAbove: false },
});

/** A fact list's frame: its rows share one border, one ground and one radius. */
export const factList = cva("flux @container/facts list-none m-0 p-0 border border-border rounded-3 bg-card overflow-hidden", {
  variants: {
    // TWO COLUMNS ON A DESKTOP (choice 6A of 2027-01-01), read from left to right: the second row stands beside the
    // first, so no rule runs over it, and one runs between the two. A row's control and words keep to its top line.
    paired: {
      true:
        "desk:grid desk:grid-cols-2 desk:[&>:nth-child(2)]:border-t-0! desk:[&>:nth-child(even)]:border-l " +
        "desk:[&>:nth-child(even)]:border-l-border desk:[&>:only-child]:col-span-full " +
        "desk:[&>*>.fw]:self-stretch desk:[&>*>.fw]:content-start",
      false: "",
    },
  },
  defaultVariants: { paired: false },
});

/**
 * One row of a fact list. A row follows another with a rule between them.
 *
 * The three qualifiers draw nothing on the row itself — its parts read them —
 * and they stay as the names the interface gives those states.
 */
export const factRow = cva("fx [.fx+&]:border-t [.fx+&]:border-t-border", {
  variants: {
    empty: { true: "fempty", false: "" },
    blocked: { true: "fblocked", false: "" },
    withTarget: { true: "fclick", false: "" },
    // A ROW WITH A CONTROL AT ITS END — a switch beside the body that opens the
    // row's subject: the body takes the line's room, the control keeps its own,
    // and a notice about the row (a refusal) wraps under both, inset as the body is.
    withControl: {
      true: "fctl flex flex-wrap items-center gap-x-4 pr-5 [&>.fw]:w-auto [&>.fw]:flex-1 [&>.fw]:min-w-0 [&>.surferr]:basis-full [&>.surferr]:ml-5 [&>.surferr]:mb-4",
      false: "",
    },
  },
  defaultVariants: { empty: false, blocked: false, withTarget: false, withControl: false },
});

/**
 * A fact row's body: the name and the value on one line, the sub-line under.
 *
 * `minmax(0, …)` on both tracks: an untruncated name would otherwise size its
 * track to its content and push the row past a 390px frame (R7). A row that
 * leads somewhere is a real button, inheriting nothing from the browser's own,
 * and the whole row answers a thumb, so it carries the 44px floor a target needs.
 */
export const factRowBody = cva(
  "fw grid grid-cols-[minmax(0,1fr)_minmax(0,auto)] items-baseline gap-x-5 gap-y-1 py-4 px-5 w-full " +
    "text-left [border:0] bg-transparent " +
    // ONE UNDER THE OTHER once the text is large for the list's width, counted in the reader's own size: side by side,
    // a long value left its name one letter a line.
    "@max-[16.5rem]/facts:[&.fw]:grid-cols-[minmax(0,1fr)] @max-[16.5rem]/facts:[&>.fr]:text-left",
  {
    // A row that opens answers the pointer with a ground (DECIDED 6 = B). Its 44px floor can be
    // taller than its words: they sit in its middle, and an empty sub-line takes no line.
    variants: {
      withTarget: { true: "min-h-[44px] content-center [&>.fs:empty]:hidden cursor-pointer hover:bg-muted", false: "" },
      // A VALUE THAT MAY WRAP (a wrapping chip, row 906) takes at most 60% of the line, so the name keeps its column;
      // `.fw` in the selector outweighs the base's tracks, whatever their order.
      valueWraps: { true: "[&.fw]:grid-cols-[minmax(0,1fr)_fit-content(60%)]", false: "" },
    },
    defaultVariants: { withTarget: false, valueWraps: false },
  },
);

/**
 * A fact's name. With no value to report, it reads as absent.
 * `wraps` is for the one kind of name that holds no space — a folder as the disk spells it: it
 * breaks inside a token rather than run past the row at 390. Every other name wraps at its words.
 */
export const factName = cva("fn text-3", {
  variants: {
    empty: { true: "text-muted-foreground font-medium", false: "font-semibold" },
    wraps: { true: "[overflow-wrap:anywhere]", false: "" },
  },
  defaultVariants: { empty: false, wraps: false },
});

/** A fact's value. A step that stopped the run says so in the danger tone. */
export const factValue = cva("fr text-3 text-right", {
  variants: { blocked: { true: "text-danger font-semibold", false: "text-muted-foreground" } },
  defaultVariants: { blocked: false },
});

/**
 * A fact's sub-line. A reason never truncates (§12, R48): it wraps and the row grows.
 * One holding chips keeps their gap, side by side or wrapped: two chips never touch.
 * One holding answers, right under a row's other acts, keeps those acts' own gap.
 */
export const factDetail = cva("fs col-span-full text-2 text-muted-foreground [overflow-wrap:anywhere]", {
  variants: { holds: { chips: "flex flex-wrap items-center gap-2", answers: "[.fs:has(.factacts)+&]:-mt-2" } },
});

/**
 * A fact row's own acts, stacked with their gap and standing off the text above
 * them: a pair of the cross-seed may offer its search AND its upload (L23), two
 * buttons that must never touch — each other, nor the line that says why.
 */
export const factActions = cva("factacts flex flex-col gap-3 mt-4");

/** A fact's key, in the mono face: what one needs reading a log or a diff. */
export const factKey = cva(
  "fk [font-family:ui-monospace,SFMono-Regular,Menlo,monospace] text-1 text-muted-foreground",
);

/** A section heading. */
export const sectionHeading = cva("h2 text-3 font-bold m-0");

/** The foot of an infinite list: the skeletons, the sentinel, the end mark. */
export const loadFooter = cva("loadfoot flex flex-col gap-5 pt-2 pr-0 pb-1 pl-0");

/** The end of a list, said once and quietly. */
export const endMark = cva(
  "endmark text-center text-2 text-muted-foreground pt-7 pr-0 pb-2 pl-0 " +
    "before:content-[''] before:block before:w-[34px] before:h-[1px] before:bg-border " +
    "before:mt-0 before:mx-auto before:mb-4",
);

/** A list that failed to load: it names the cause and offers a retry. */
export const loadError = cva(
  "loaderr [border:1px_solid_color-mix(in_oklab,var(--color-danger)_45%,transparent)] " +
    "[background:color-mix(in_oklab,var(--color-danger)_8%,transparent)] " +
    "rounded-3 p-5 text-3 leading-[1.45] [&_b]:text-danger-text",
);

/**
 * The same, for rows met in the middle of a list: said over the port's foot, where the reader is,
 * on an opaque ground, since the list passes under it.
 */
export const farLoadError = cva(
  "sticky z-10 bottom-[calc(var(--tm-bottom-bar-h,0px)+var(--spacing-4))] mt-5 " +
    "border border-danger bg-popover rounded-3 p-5 text-3 leading-[1.45] [&_b]:text-danger-text",
);

/** Its retry. */
export const loadErrorAction = cva(
  "mt-4 w-full border border-border bg-transparent text-foreground text-3 font-semibold p-4 rounded-2",
);

/**
 * The footer's own action — what a spent list offers to load more.
 *
 * A CONTROL AT THE FOOT OF A LIST IS SECONDARY TO THE LIST: it is offered
 * after the reading rather than competing with it, so it takes the button
 * system's `footer` size rather than the `screen` size a primary action
 * carries. What is left here is its MOOD — an outline, a transparent ground —
 * and the mood is all this factory spells.
 *
 * ITS SIZE IS NOT WRITTEN HERE, AND THAT IS THE POINT. It used to be, and the
 * duplicate spelling was held equal to the retry's by a test because the size
 * lived in two places. It now lives in one: the call site asks
 * `actionButton({ size: "footer" })` for it, so a size this catalogue does not
 * offer cannot be given to a button at all — the operator's ruling, enforced
 * by the type rather than by a reviewer.
 *
 * The icon it carries is sized by that same branch. Left to itself an `<svg>`
 * takes the replaced-element default and the flex box stretches it: measured
 * at 227 px, in a button 245 px tall.
 */
export const loadFooterAction = cva(
  "border border-border bg-transparent text-foreground",
);

/**
 * A topic — a rubric of settings, or of maintenance actions, or a jump from
 * Système into either.
 *
 * IN `ui/` AND NOT IN A FEATURE: three surfaces draw one, and two features
 * never import each other (invariant 7). It was written feature-local because
 * Configuration is where it is documented, and the boundary guard found the
 * other two the same day.
 *
 * (was: A topic: a rubric of settings, or of maintenance actions.) */
export const topicRow = cva(
  // THE COUNT GOES UNDER THE WORDS once they no longer hold beside it, the room they need counted in the reader's size.
  "topic flex flex-wrap items-center gap-x-6 gap-y-2 w-full text-left border rounded-3 " +
    "[&_.rt]:block [&_.rt]:text-5 [&_.rt]:font-semibold " +
    "[&_.rs]:block [&_.rs]:mt-1 [&_.rs]:text-3 [&_.rs]:text-muted-foreground [&_.rs]:leading-[1.4] " +
    "[&_.rn]:flex-none [&_.rn]:text-3 [&_.rn]:font-semibold [&_.rn]:text-muted-foreground",
  // NO WIDER THAN ITS WORDS on a desktop, at the end of its line: a door, never a card across the window.
  {
    variants: {
      fit: { true: "desk:w-max desk:self-end desk:mb-0 desk:py-4 desk:[&_.rt]:inline desk:[&_.rs]:inline desk:[&_.rs]:ml-4", false: "" },
      // A CARD ON ITS OWN, or a row of an index standing beside what it opens: flat there, the one shown marked
      // as the menu marks its page.
      place: {
        card: "border-border bg-card hover:bg-muted p-6 mb-4 text-foreground",
        pane: "border-transparent bg-transparent hover:bg-muted p-6 mb-1 text-foreground",
        current: `border-transparent p-6 mb-1 [&_.rs]:font-normal ${CURRENT_PLACE}`,
      },
    },
    defaultVariants: { fit: false, place: "card" },
  },
);

/**
 * The « N results » line.
 *
 * IN `ui/` because two surfaces count: the add screen's search and the release
 * screen's candidates. Two features never import each other (invariant 7).
 * `flush` is the count set in a panel that already pads it.
 */
export const resultCount = cva("rescount text-2 text-muted-foreground", {
  variants: { flush: { true: "p-0", false: "pt-6 px-7 pb-0" } },
  defaultVariants: { flush: false },
});

/**
 * A disclosure: a summary a finger opens, and what it folds away.
 *
 * NATIVE, and that is the point: `<details>` is closed until asked, and its
 * folded content is not rendered at all — not merely hidden by a style that
 * could be overridden. The marker is replaced by a drawn chevron so the
 * affordance reads the same on every platform.
 */
export const disclosure = cva(
  "block [&>summary]:flex [&>summary]:items-center [&>summary]:cursor-pointer [&>summary]:list-none " +
    "[&>summary::-webkit-details-marker]:hidden " +
    // THE ONE CHEVRON, the seasons' own: a `›` in a chip, turning a quarter
    // when the fold opens — every fold of the app wears it.
    "[&>summary::before]:content-['›'] [&>summary::before]:grid [&>summary::before]:place-items-center " +
    "[&>summary::before]:flex-[0_0_auto] [&>summary::before]:w-[20px] [&>summary::before]:h-[20px] " +
    "[&>summary::before]:rounded-2 [&>summary::before]:bg-muted [&>summary::before]:text-foreground " +
    "[&>summary::before]:text-5 [&>summary::before]:font-bold [&>summary::before]:[line-height:1] " +
    "[&>summary::before]:[transition:transform_var(--duration-2)_var(--ease-standard)] " +
    "open:[&>summary::before]:[transform:rotate(90deg)]",
  {
    variants: {
      kind: {
        // An action folded in place: a primary-coloured summary at the finger's floor.
        plain: "[&>summary]:gap-2 [&>summary]:min-h-[44px] [&>summary]:text-3 [&>summary]:font-semibold " +
          "[&>summary]:text-primary-text",
        // A season of a series: the rule between seasons, an uppercase summary.
        // Its summary WRAPS: « Saison 3 » is one flex item that never breaks,
        // and a row crowded with marks (« 6/7 », « 1 manquant », « 3 à venir
        // · dès le … ») carries them onto the next line instead (§ 12) — a
        // summary that shrank its items broke the title into « Saison / 3 ».
        // The marks after « Saison n » follow its count, save the one that leads it
        // (`data-before-count`, a live recovery's): the count keeps its column. The fold is
        // the container a mark asks its width of (invariant 12).
        season: "season @container/season [border-top:1px_solid_var(--color-border)] first-of-type:[border-top:0] py-4 " +
          "[&>summary>:not([data-before-count])]:order-1 " +
          "[&>summary]:flex-wrap [&>summary]:gap-4 [&>summary]:py-2 [&>summary]:text-2 [&>summary]:font-bold " +
          "[&>summary]:uppercase [&>summary]:[letter-spacing:0.06em] [&>summary]:text-muted-foreground",
      },
      // A LINE THAT MAY TAKE A SECOND ONE KEEPS ITS ROOM: where the season is narrow, the mark of a step stands on a
      // line of its own, and the line went from 28 to 55 px under the finger as its recovery began (2027-01-01).
      room: { true: "[&>summary]:@max-[560px]/season:min-h-[55px]", false: "" },
    },
    defaultVariants: { kind: "plain" },
  },
);
