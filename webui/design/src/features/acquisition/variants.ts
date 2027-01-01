// ACQUISITION'S ADD SCREEN, as typed variants.
//
// AND DÉCOUVRIR'S SHAPES, « Suivis »' cadence line, and the small segmented
// control the add screen and the drawer share.
//
// The engine's gestures still find these surfaces by their class —
// `.deck`, `.dcard`, `.dhint.l`, `.dhint.r` — and write `dragging`, `out` and
// `gone` straight to them, so each factory keeps its identity class and carries
// those states as class-qualified utilities. The deck card's one- and three-letter
// parts lead with a utility, and the markup writes `p`, `cap`, `t`, `m` and `why`
// beside them.
import { cva } from "../../ui/cva";

/** The add screen's form block. */
export const addForm = cva("addform pt-6 px-7 pb-0");

/** A row of the form: the field, then the button that acts on it. */
export const addRow = cva("addrow flex gap-4 mt-4");


/**
 * The results list.
 *
 * Search results are a card LIST like any other: the GAP comes from the
 * section, so the list cannot drift from the others by editing one number
 * here. This carries the screen's padding and nothing else.
 */
export const resultList = cva("reslist pt-5 px-7 pb-8");

/** The suggested searches. */
export const suggestions = cva("sugg flex flex-wrap gap-3 pt-6 px-7 pb-0");

/** One suggested search. */
export const suggestionChip = cva(
  "border border-border bg-transparent text-muted-foreground text-3 py-2 px-5 rounded-full",
);

/**
 * The « by identifier » box. The fold inside it is the interface's one
 * disclosure, chevron and all; the box only places it on the screen.
 */
export const byIdentifier = cva("byid mt-7 mb-0 border border-border rounded-3 py-2 px-6");

/**
 * Where the « by identifier » box sits: inside the form's own inset.
 *
 * THE INSET IS A PADDING, NEVER THE BOX'S MARGIN (row 786 j). On a desktop a scrollport centres its children and
 * caps them at the column (`scrollport`), which overrides a child's side margins: the box wore `mx-7` and stood the
 * whole column wide, 14 px past the search field on each side. The padding of this place survives the centring, so
 * the box and the field above it share one edge at every width.
 */
export const byIdentifierPlace = cva("px-7");

/** Which folder an identification is for, at the bar's right end. */
export const identifyFolder = cva("ml-auto text-2 text-muted-foreground");

/** Where the identification's notice sits, above the search. */
export const identifyNotice = cva("pt-6 px-7");

/** Where the empty search's note sits. */
export const emptyNotePlace = cva("p-7");

/** The provider switch, at its own width at the start of the fold. */
export const providerSwitchPlace = cva("self-start");

/** The disclosure's contents. */
export const byIdentifierBody = cva("byidin mt-2 mb-4 flex flex-col gap-4");

/** The media an identifier names, one card each. */
export const byIdentifierFound = cva("flex flex-col gap-4");

/** Why an action is refused. */
export const refusalReason = cva("whyoff text-2 text-danger-text");

/** What a provider's identifier holds, said before anything is typed — a hint, never a refusal. */
export const identifierHint = cva("text-2 text-muted-foreground");

/**
 * The add screen's scroller, a column its bar can be pushed to the end of.
 *
 * « 1 média ajouté » is the last child and sticks to the bottom only once the content is taller than the screen:
 * under a short list of results it floated in the middle. The column gives it the free space (`mt-auto`); its
 * children keep their height, and the column's width: a centred child of a flex column is only as wide as its words.
 */
export const addViewport = cva("flex flex-col [&>*]:shrink-0 [&>*]:w-full");

/**
 * The screen's footer.
 *
 * ANCHORED TO THE BAR, not to the screen's edge. A sticky offset is counted from inside the scroller's padding,
 * which already holds the tab bar's height and `--spacing-7`: only the latter is taken back, or the bar's height
 * was counted twice and the message floated above it.
 *
 * IT OVERLAYS THE LIST AND DOES NOT RESERVE ITS SPACE, arbitrated by the
 * operator on 2026-08-29: « c'est une notification comme une autre, elle est
 * fermable ». A notification passes over what it announces and leaves; what it
 * may not do is settle there with no way out, which is what this bar did for as
 * long as its only exit was painted white on white (B-139).
 */
export const addFooter = cva(
  "addfoot sticky mt-auto mb-[calc(-1*var(--spacing-7))] bottom-[calc(-1*var(--spacing-7))] flex items-center gap-5 " +
    "pt-5 px-7 pb-[calc(env(safe-area-inset-bottom)+var(--spacing-5))] " +
    "bg-popover border-t border-border text-3",
);

/** The footer's own action. */
export const addFooterAction = cva(
  "ml-auto [border:0] bg-transparent text-primary font-semibold text-3",
);

/**
 * The footer's dismissal.
 *
 * A notification is dismissible or it is a state of the screen. The touch box
 * is written as an arbitrary value on purpose — 44px is a target, not a
 * spacing step, and the scale stops at 24px, so writing it as one would be a
 * lie about which system it belongs to (`styles/theme.css`).
 */
export const addFooterDismiss = cva(
  "grid place-items-center size-[44px] -mr-4 [border:0] bg-transparent " +
    "text-muted-foreground [&>svg]:size-5",
);

/** « Suivis »' line saying when the machine searches next. */
export const cadence = cva("cadence text-2 text-muted-foreground pt-4 px-7 pb-0");

/**
 * The surface holding the deck: the body, with less room under the pile. The
 * utility is qualified by its own class so it outranks the body's own padding.
 *
 * IT CLIPS ON x, at the port's own edges, so a card thrown off the pile leaves
 * through the surface's edge rather than past the page's: `clip`, not `hidden`,
 * so the body does not become a scroll container and the pile's depth still
 * shows below it.
 */
export const deckBody = cva("deckbody [&.deckbody]:pb-5 [overflow-x:clip]");

/**
 * The note over the deck saying its source refused our key or did not answer (row 916): set in by the body's own
 * side margins, so its edges stand where the cards' do, never flush to the screen's.
 */
export const sourceNoteBox = cva("px-7 pt-5");

/**
 * The pile. No `flex: 1`: in a column flex container that sets a 0 basis on the
 * vertical axis, which silently overrides the height the deck measures.
 */
export const deckPile = cva(
  "deck relative flex-[0_0_auto] min-h-[340px] touch-pan-y select-none [&_img]:[-webkit-user-drag:none] " +
    // TWO POSTERS WIDE on a desktop (ruling 6A, 2027-01-01): the pile keeps the height the deck measures and takes
    // its width from it, centred — the poster at the left half, never cropped, and what is known of it at the right.
    "desk:self-center desk:aspect-[4/3] desk:max-w-[calc(100%-32px)]",
);

/**
 * One card of the pile. The cards behind say « there is more » without costing
 * a pixel of the card being read, and one joining the back rises from under the
 * deck. The two curves differ on purpose: the card settles a touch after it has
 * finished fading, which reads as picked up rather than snapped.
 */
export const deckCardFrame = cva(
  "dcard absolute inset-0 flex flex-col desk:flex-row border border-border rounded-4 bg-card overflow-hidden " +
    "[box-shadow:var(--mq-shadow-pop)] origin-[50%_100%] will-change-transform " +
    "[transition:transform_var(--duration-4)_var(--ease-emphasized),opacity_var(--duration-3)_var(--ease-standard)] " +
    "data-[depth='1']:[transform:translateY(9px)_scale(0.955)] data-[depth='1']:opacity-75 " +
    "data-[depth='2']:[transform:translateY(18px)_scale(0.91)] data-[depth='2']:opacity-45 " +
    "data-[depth='3']:[transform:translateY(30px)_scale(0.86)] data-[depth='3']:opacity-0 " +
    // THE CAPTION IS THE TOP CARD'S ALONE: the strip a card behind shows under the pile says « there is more », and
    // the last line of its caption (its reason) was cut there by the pile's edge.
    "[&:not([data-depth='0'])_.cap]:opacity-0 [&:not([data-depth='0'])_[data-deck-facts]]:opacity-0 " +
    "[&.dragging]:transition-none [&.out]:opacity-0 " +
    "select-none [-webkit-touch-callout:none] [&_img]:[-webkit-user-drag:none] [&_img]:[-webkit-touch-callout:none]",
);

/** The deck card's poster: the control that opens the sheet, filling the card. */
export const deckPoster = cva(
  "flex-1 min-h-0 block w-full [border:0] p-0 bg-muted relative [font-size:var(--text-display)] leading-none " +
    "[&_img]:w-full [&_img]:h-full [&_img]:object-cover [&_img]:block " +
    "desk:flex-none desk:w-1/2",
);

/**
 * The caption on the poster's foot, on a gradient that closes on a solid colour.
 * It reserves the floating « + »'s footprint rather than running under it.
 */
export const deckCaption = cva(
  "desk:hidden absolute [inset:auto_0_0] pt-[40px] pr-[76px] pb-[12px] pl-[14px] text-left " +
    "[transition:opacity_var(--duration-3)_var(--ease-standard)] " +
    "[background:linear-gradient(to_bottom,transparent,color-mix(in_oklab,var(--color-card)_72%,transparent)_46%,var(--color-card))]",
);

/** The deck card's title. */
export const deckTitle = cva("block text-7 font-bold tracking-[-0.015em] leading-[1.15]");

/** The deck card's year, kind and rating. */
export const deckMeta = cva("block mt-1 text-3 text-muted-foreground");

/** Why the suggestion is made, set off by a rule on its left. */
export const deckReason = cva(
  "block mt-3 text-2 text-muted-foreground border-l-2 border-border pl-4 leading-[1.4] " +
    "[&_b]:text-foreground [&_b]:font-semibold",
);

/**
 * The place of the card's column on a desktop, empty in the card's markup and filled by `deck-columns.tsx`. A phone
 * never lays it out.
 */
export const deckFactsPlace = cva(
  "hidden desk:flex desk:flex-col desk:flex-1 desk:min-w-0 desk:min-h-0 " +
    "[transition:opacity_var(--duration-3)_var(--ease-standard)]",
);

/** The column: from the poster's top to its foot. */
export const deckColumn = cva("flex flex-col h-full min-h-0 text-left");

/** Its title and facts, which stay while the rest scrolls. */
export const deckColumnHead = cva("flex-none pt-7 px-7 pb-5");

/** The title as the control that opens the sheet: a button that reads as the words it holds. */
export const deckColumnOpener = cva("block w-full text-left p-0 [border:0] bg-transparent [font:inherit] text-inherit");

/**
 * What is read of the medium: the part that gives way, and scrolls. Its foot fades, so a text that goes on below is
 * seen to: a desktop's scrollbar may not be drawn. The same room of padding keeps the last line clear at the end.
 */
export const deckColumnRead = cva(
  "flex-1 min-h-0 overflow-y-auto overscroll-contain px-7 pb-8 flex flex-col gap-6 [&>*]:flex-none " +
    "[mask-image:linear-gradient(to_bottom,black_calc(100%-32px),transparent)]",
);

/**
 * The foot: why it is suggested, then the acts, against the card's bottom so they stand at one place card after card.
 */
export const deckColumnFoot = cva("flex-none flex flex-col gap-4 pt-5 px-7 pb-7");

/** The two acts a swipe also makes, side by side. */
export const deckColumnSwipes = cva("flex gap-4");

/**
 * The sheet's trailer row alone: its component draws the sheet's banner over it, which the card has no use for, the
 * poster standing beside it; and its « no trailer » notes, which the card does not say.
 */
export const deckTrailer = cva("[&_[data-part=hero]]:hidden [&_[data-part=no-info]]:hidden [&_.trailer]:mt-0");

/**
 * The verb a swipe shows under the thumb, on the side the card is going. The two
 * directions do not mean the same thing: « Passer » decides nothing and does not
 * wear the colour of a refusal; « Pas intéressé » removes the card.
 */
export const deckHint = cva(
  "dhint absolute top-[14px] py-2 px-5 rounded-full border-2 text-3 font-extrabold tracking-[0.03em] opacity-0 " +
    "[transition:opacity_var(--duration-1)_var(--ease-standard)] pointer-events-none",
  {
    variants: {
      side: {
        left:
          "l left-[14px] [transform:rotate(-9deg)] border-muted-foreground text-muted-foreground " +
          "[background:color-mix(in_oklab,var(--color-muted-foreground)_12%,var(--color-card))]",
        right:
          "r right-[14px] [transform:rotate(9deg)] border-danger text-danger-text " +
          "[background:color-mix(in_oklab,var(--color-danger)_14%,var(--color-card))]",
      },
    },
  },
);

/**
 * A resolution candidate's body, which IS a button: it opens the candidate's
 * sheet, as its poster does (B-578); « Choisir » beside it picks.
 *
 * THE BUTTON'S OWN DEFAULTS ARE UNDONE HERE, because this prototype carries no
 * preflight: a `<button>` arrives with the browser's small control font, its
 * control text colour, a padding and centred text, while the body's box comes
 * from `cardBody()`, worn beside this factory. Only what makes a button read as
 * the text it holds is written here, and so it claims no anchor of its own.
 */
export const candidateCard = cva("text-left p-0 [font:inherit] text-inherit");

/** Where the « Choisir » button sits at a candidate card's right edge. It is the
 *  interface's primary action button, at its 44 px, the ONLY control that picks,
 *  and never a check mark — a mark on every card read as « already selected »
 *  (B-500). An action button fills its row by default; here it takes its
 *  label's width.
 *
 *  AT THE CARD'S FOOT, NOT ITS MIDDLE (R409). Centred, it met the title's line on
 *  a candidate whose provider gave no synopsis: the body, two short lines and a
 *  chip, sat centred on the poster and the button's 44 px reached up to the
 *  title. At the foot it stands after the meta whatever the body holds. */
export const pickPlace = cva("flex-none self-end ml-auto mr-5 mb-5 [&>button]:w-auto");

/**
 * Two or three feet on one line. A card of « À traiter » that offers several
 * answers — confirm or correct a match, relaunch or abandon a step — lays them
 * side by side where their words fit on one line each; where they do not, each takes a line of its own, never a
 * button of three lines. Each foot keeps the touch floor.
 *
 * THREE LABELS TAKE LESS SIDE PADDING: at the screen size's own, « Corriger »,
 * « Revérifier » and « Abandonner » ran past the card's edge. A card too narrow
 * even so wraps the row, and never lets a foot leave the card.
 */
export const footRow = cva(
  "flex flex-wrap gap-4 [&>*]:[flex:1_0_max-content] [&>*]:max-w-full [&>*]:[text-wrap:balance] [&>*]:min-h-[44px] " +
  "[&:has(>:nth-child(3))>*]:px-4",
);

/**
 * An origin beside its one foot. A card of « À traiter » that offers one answer
 * lays the line saying who asked beside it rather than under its reason: one
 * line more made the card taller than its poster can follow. The foot keeps its
 * label whole and the touch floor, at its label's width: an action button fills
 * its row by default, and filling this one left the line no width at all. The
 * line takes what remains and wraps there — cut, it hid who asked (§ 12).
 *
 * A FOOT TOO LONG FOR THE ROW TAKES ITS OWN LINE: « Ouvrir le profil de qualité → » is wider than the room a
 * 320 px card leaves beside its origin line, and cut at the card's edge (`responsive.py`, `acq-search-filtered-todo`).
 * The row wraps, the origin line keeps the first line whole and the foot stands under it at the right, where it
 * stands beside the line on a wider card. It never exceeds the row, so a label wider than the card wraps inside
 * it, balanced over its lines (never the arrow alone on the second).
 *
 * THE LINE KEEPS SIX REMS, or the foot goes under it: with no width of its own it was left one letter's, and stood
 * upright beside « Ouvrir la taille maximale d'un film → » at 390 px.
 *
 * ON A STEADY CARD IT KEEPS THREE, over two lines at most, an ellipsis after them: the act of a step (« Chercher
 * maintenant », a download removed) went under the line and made the card 22 px taller than at the step before.
 */
export const originRow = cva(
  "flex flex-wrap items-center gap-4 mt-4 [&>button]:mt-0 [&>button]:flex-none [&>button]:w-auto " +
  "[&>button]:ml-auto [&>button]:max-w-full [&>button]:[text-wrap:balance] " +
  "[&>button]:min-h-[44px] [&>span]:min-w-0",
  {
    variants: {
      steady: {
        true: "[&>span]:flex-[1_1_3rem] [&>span]:[display:-webkit-box] [&>span]:[-webkit-line-clamp:2] "
          + "[&>span]:[-webkit-box-orient:vertical] [&>span]:overflow-hidden",
        false: "[&>span]:flex-[1_1_6rem]",
      },
    },
    defaultVariants: { steady: false },
  },
);

/** The decision block's heading, a step above its facts (L24 S1). */
export const decisionHeadingPlace = cva("mb-3");

/**
 * The line naming the source a deck came from (row 924), over the deck in both modes, quiet as « Suivis »' cadence
 * line: it informs, it asks nothing.
 */
export const deckSourceLine = cva("text-2 text-muted-foreground pt-4 px-7 pb-0");

/** The label and the field of a film's year, in its journey's panel. */
export const filmYearForm = cva("flex flex-col gap-2 mt-6 mb-4 text-3 text-muted-foreground");

/** The field a film's year is typed in. */
export const filmYearField = cva(
  "w-full min-w-0 rounded-3 border border-border bg-background text-foreground text-6 py-4 px-5 "
    + "[font-family:inherit] outline-none focus-visible:outline-2 focus-visible:outline-primary",
);

/**
 * The follows' rows, at the height of a card saying all it can on one line each: its asks' sentence, three pixels over
 * the card's own floor, came and went with each search and moved every follow under it. A card with an act at its foot
 * (« Suivre aussi ») keeps the room of that sentence too, two lines of it at a phone's width.
 */
export const followRows = cva(
  "[&_.card]:min-h-[130px] [&_.card:has([data-part='card/foot'])]:min-h-[196px] "
    + "desk:[&_.card:has([data-part='card/foot'])]:min-h-[166px]",
);
