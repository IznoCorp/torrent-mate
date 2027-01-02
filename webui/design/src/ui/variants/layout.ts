// THE SHELL OF A SURFACE — what holds a page, a screen or a sheet, and the
// chrome around it.
//
// ONE OF THE THREE FILES `ui/variants.ts` RE-EXPORTS. They were one module
// until it reached 518 lines against a ceiling of 400 (invariant 6). The split
// follows a SUBJECT, and the barrel keeps every call site unchanged.
import { cva } from "../cva";

/** The page body: the column every surface's sections stack in. */
export const body = cva("body flex flex-col gap-7 pt-5 px-7 pb-8", {
  // AN INDEX, A FORM OR A TEXT READS IN A COLUMN on a desktop, where the page takes the whole width.
  variants: { bounded: { true: "desk:mx-auto desk:w-full desk:max-w-[var(--tm-column-w)]", false: "" } },
  defaultVariants: { bounded: false },
});

/** The page's title, in the top bar of a desktop. */
export const pageTitle = cva("m-0 mr-2 text-7 font-semibold tracking-[-0.015em] whitespace-nowrap");

/** One section of a page. */
export const section = cva("sec flex flex-col gap-4");

/**
 * The cards a fold holds. A fold's cards are not children of a `section`, so they
 * lacked the column the section gives its own: they touched each other (B-682).
 * It spends the SAME gap as `section` — header to first card, and card to card —
 * so a folded list reads like every other.
 */
export const foldedCards = cva("flex flex-col gap-4 pt-4");

/** A section's header row: a title, an optional status dot, a count pushed right. */
export const sectionHead = cva(
  "sechead flex items-center gap-4 w-full [border:0] bg-transparent py-1 px-0 text-left",
);

/** The section title. */
export const sectionTitle = cva("t text-3 font-bold tracking-[0.01em]");

/** The count at the end of a section header. */
export const sectionCount = cva("k ml-auto text-2 font-bold text-muted-foreground");

/** A screen: the layer that slides in over a page. */
export const screen = cva(
  "screen absolute inset-0 bg-background z-[45] flex flex-col " +
    "transition-[transform] duration-300 ease-standard " +
    // ON A DESKTOP A SCREEN COVERS THE PAGE, NEVER THE MENU pinned beside it nor the top bar, which keeps
    // the connection and the account in sight (choice 1A).
    "desk:left-[var(--tm-rail-w)] desk:top-[var(--tm-head-h)]",
  {
    variants: {
      // OPEN IS A STATE THE VARIANT SAYS. A screen waits off to the right and
      // invisible; open, it wears the `open` name the shell's own selectors read.
      open: {
        false: "[transform:translateX(100%)] invisible",
        true: "open [transform:none] visible",
      },
    },
    defaultVariants: { open: false },
  },
);

/**
 * A screen's top bar.
 *
 * ONE back control for every page. A floating variant over the image created a
 * second design — white — which on screens without an image OVERLAPPED the
 * title instead of pushing it. A bar in the flow can cover nothing, and it
 * reads the same everywhere.
 */
export const screenBar = cva(
  "screenbar flex-none flex items-center gap-3 py-5 px-6 bg-background",
  {
    variants: {
      // ITS CONTROLS ON THE EDGES OF WHAT IT LEAVES on a desktop (DECIDED 1): « Retour » above the reading column,
      // never at the window's far left; above the wide sheet's own edge, or the page's, where the screen is one.
      over: {
        column: "desk:px-[max(var(--spacing-6),calc((100%-var(--tm-column-w))/2+var(--spacing-6)))]",
        sheet: "desk:px-[max(var(--spacing-9),calc((100%-1680px)/2+var(--spacing-9)))]",
        page: "desk:px-7",
      },
    },
    defaultVariants: { over: "column" },
  },
);

/** What a screen's bar says at its right end — the sheet's address, the profile's name. */
export const screenBarNote = cva("m-0 ml-auto text-2 font-normal text-muted-foreground");

/**
 * The back control itself.
 *
 * ITS INK IS THE BRAND'S TEXT VARIANT, NOT THE MARK. The control is a label on
 * the bar's ground, and the mark is a fill tone: on the light theme it reads
 * far under AA against near-white, which is the case `--color-primary-text`
 * exists for. On the dark theme the two tokens are the same colour.
 *
 * `floor` GROWS IT TO A FINGER'S TARGET, 44 px tall. It is a variant rather than
 * the default because the control is 25.55 px of ink and the grown box pushes
 * what follows it down: a screen takes it where that move is part of its own
 * drawing, and the others keep their bar where it is.
 */
export const backAction = cva(
  "fback flex items-center gap-2 [border:0] bg-transparent text-primary-text text-4 font-semibold py-2",
  // The grown control grows sideways too, its ink left where it was: a focus ring then stands as
  // far from the words at their sides as above and below them.
  { variants: { floor: { true: "min-h-[44px] px-4 -mx-3", false: "px-1" } }, defaultVariants: { floor: false } },
);

/**
 * A scrollport — the element a surface scrolls inside.
 *
 * FIVE SCREENS WEAR THIS BESIDE THE SHELL, and that is what made converting it
 * as « the shell's `<main>` » wrong: the class was a shared primitive all
 * along. Its utilities went onto one element in phase 5, and the five screens
 * silently stopped scrolling, and it surfaced as a lost
 * scroll POSITION two rules away.
 *
 * It ESTABLISHES the container the gallery's three `@container port` queries
 * ask. A component asks the width it HAS, never the window's (invariant 12).
 */
export const scrollport = cva(
  "port @container/port flex-auto min-h-0 overflow-y-auto overflow-x-clip " +
    "overscroll-y-none [-webkit-overflow-scrolling:touch] " +
    "pb-[calc(var(--tm-bottom-bar-h,0px)+var(--tm-notice-h,0px)+var(--spacing-7))] " +
    // A SCREEN READS IN THE COLUMN on a desktop (DECIDED 1, 4): what it holds is centred and
    // capped, and the scrolling stays the whole port's, so a wheel over the margin scrolls it.
    "desk:[&>*]:mx-auto desk:[&>*]:max-w-[var(--tm-column-w)]",
);

/** The scrim behind a sheet. */
/* THE EXIT IS SEEN, and it was not (B-249). `visibility` is not an animatable
   property in the way `opacity` is: declared in the transition list it SWAPS at
   one end of the duration rather than interpolating, and left OUT of it — which
   it was — it swaps on the first frame. So the scrim went `hidden` immediately
   while its opacity spent 200 ms fading behind a curtain nobody could see: the
   dimmed page snapped to full brightness in ONE frame, and the producers that
   wait 260 ms for the layer to « finish leaving » were waiting for something
   already over. Measured frame by frame, on the operator's own path.

   The idiom is the standard one and it reads oddly until it is said out loud:
   `visibility` transitions with a DELAY equal to the fade, so it holds
   `visible` for the whole exit and flips at the end. Nothing at REST changes —
   closed is still `hidden` at `opacity: 0`.

   AND IT IS ON THE CLOSED STATE ONLY, which is not decoration. Putting
   `visibility` in the transition list on BOTH states broke focus entry into the
   sheet: `app/focus.ts` focuses into a layer the instant `data-open` appears,
   synchronously, and an element whose `visibility` is still resolving is not
   focusable — `focus()` on it does nothing, silently, with no error and no
   return value to check. R81 caught it, and it is the one hold in this suite
   that reads that instant. Entering, the layer is `visible` with no transition
   at all; leaving, the delay holds it.

   AND IT STOPS TAKING THE FINGER AT ONCE, which the fade deliberately does not
   (B-338). `visibility: visible` is HIT-TESTABLE as well as visible, so while
   the delay above holds this layer through its exit, `elementFromPoint` at the
   centre of the screen that has just arrived answered the scrim — opaque to a
   finger at `opacity: 0`, ranked above the screen — and a tap there was
   swallowed by a click handler closing layers that were already closed. The tap
   was not mis-routed; it was lost. `pointer-events` is neither delayed nor
   transitioned: the exit is SEEN for its whole length and reachable for none of
   it, which is the half of B-249's idiom that was never the point. */
// The scrim darkens WITH the rise rather than ahead of it — same step, so the
// ground and the layer are one gesture (operator, 2026-08-31).
const SCRIM_OPEN = {
  variants: { open: { true: "open opacity-100 visible transition-[opacity]",
                      false: "opacity-0 invisible pointer-events-none "
                             + "transition-[opacity,visibility] "
                             + "[transition-delay:0s,450ms]" } },
  defaultVariants: { open: false },
} as const;
export const sheetScrim = cva(
  "scrim absolute inset-0 bg-scrim duration-450 ease-emphasized z-[46]",
  SCRIM_OPEN,
);
// UNDER THE MENU the same ground is ranked above the tab bar, which it dims beside
// the drawer as it dims the page.
export const drawerScrim = cva(
  "scrim absolute inset-0 bg-scrim duration-450 ease-emphasized z-[53]",
  SCRIM_OPEN,
);
// UNDER A CONFIRMATION the same ground is ranked above the menu and the sheet, so
// it covers them as it covers a page (C1's reader, 2026-09-30).
export const dialogScrim = cva(
  "scrim absolute inset-0 bg-scrim duration-450 ease-emphasized z-[55]",
  SCRIM_OPEN,
);

/** Where the sheet stands as a layer: over everything the page draws, its free corners rounded. */
const SHEET_OVER = "bottom-0 rounded-t-4 desk:top-0 desk:rounded-l-4";
/** Where it waits: past the edge it slides from. */
const SHEET_AWAY = "[transform:translateY(100%)] desk:[transform:translateX(100%)] invisible";

/**
 * The bottom sheet.
 *
 * THE TAB BAR DOES NOT SIT ABOVE THIS LAYER ANY MORE (B-248, dictated by the
 * operator on 2026-08-30 from a screenshot). It used to: the sheet was z-47
 * under the bar's z-50, so it rose BEHIND the chrome and reserved the bar's
 * height in its own body so its last action stayed reachable. The sheet paints
 * OVER the bar now — while a bottom layer is open the bar is not seen.
 *
 * THE ANCHORING IS UNCHANGED and that is the correction the operator made to
 * the first reading of this entry: the sheet still rises from the screen's
 * bottom edge (`bottom-0`), NOT from the bar's top edge. What moves is the
 * RANK; what goes is the padding that compensated the overlap. The
 * confirmation at 56 is the precedent, and the ranked list in
 * `ui/variants/frame.ts` is where both are written down.
 *
 * INTERACTION IS UNCHANGED: `app/focus.ts` already marks the background
 * `inert` while a layer is open, `#nav` among the thirteen elements it names,
 * and `inert` takes an element out of hit-testing as well as out of the focus
 * order. The bar was never tappable under a layer. It was VISIBLE.
 */
export const bottomSheet = cva(
  "sheet absolute left-0 right-0 bg-popover border-t border-border " +
    // NO RING OF ITS OWN: a panel with no control to focus is focused whole, and its ring is
    // cut by the screen's edges. Its controls keep theirs.
    "outline-none " +
    "rounded-b-none max-h-[78%] flex flex-col " +
    // The transition lives in the base because the state that CANCELS it is
    // not a prop: the drag handler writes `dragging` straight to the DOM
    // through a ref, exactly as the legacy one did, so the cancelling is a
    // class-qualified utility that reads the class wherever it was written.
    "[&.dragging]:transition-none " +
    // `visibility` joins the transition on the CLOSED state for B-249's reason
    // — see `sheetScrim` above, including why it is the closed state ONLY.
    // THE DRAWN RISE (operator, 2026-08-31). The panel comes up over ~0.45s on
    // a wide decelerating curve, its content already composed — poster
    // included — so the whole layer is ONE movement rather than a slide with
    // pieces arriving inside it. It replaces the poster's flight from tile to
    // panel, which the operator withdrew after watching it in slow motion:
    // « pas fluide du tout, même très dérangeante ».
    //
    // The step is `--duration-4` and the curve `--ease-emphasized`; both are
    // the scale's own, and the exact pair is a DRAWING that the operator
    // validates on video, not a constant with a proof.
    "duration-450 ease-emphasized " +
    // A SIDE SHEET ON A DESKTOP (DECIDED 3, his precision « latérale droit du coup le panneau sur
    // desktop (pas gauche côté menu) »): the same layer on the RIGHT edge, opposite the menu, full
    // height, the list readable beside it. It leaves to the right, and its drag follows that axis.
    "desk:left-auto desk:w-[var(--tm-sheet-w)] desk:max-h-none desk:border-t-0 desk:border-l desk:rounded-t-none",
  {
    variants: {
      at: {
        open: `open z-[52] ${SHEET_OVER} [transform:none] visible transition-[transform]`,
        // B-249's idiom: `visibility` is delayed by the SLIDE'S OWN LENGTH, so
        // the layer stays hit-testable until it has finished leaving and the
        // screen behind it does not flash. The delay was 300ms while the step
        // three lines above moved to `--duration-4` — 450 — so the sheet went
        // `invisible` 150ms before it had finished sliding, which is the cut
        // the idiom exists to prevent, in the wave that lengthened the step.
        closed: `z-[52] ${SHEET_OVER} ${SHEET_AWAY} transition-[transform,visibility] [transition-delay:0s,450ms]`,
        // BESIDE ITS LIST (choice 2B of 2027-01-01): a part of the page, under the top bar. Its rank is `sheetBeside`'s.
        docked: "desk:top-[var(--tm-head-h)] bottom-[var(--tm-save-bar-h,0px)] [transform:none] visible transition-none",
        // THE LIST IT STOOD BESIDE IS GONE, and it with it: a part of the page does not slide away.
        gone: `z-[52] ${SHEET_OVER} ${SHEET_AWAY} transition-none`,
      },
    },
    defaultVariants: { at: "closed" },
  },
);

/** The sheet's rank beside its list: over the page, under every layer and every screen. */
export const sheetBeside = cva("z-[44]");

/**
 * The grab handle.
 *
 * `touch-none` is COMPOSITOR-FACING: a
 * drag on the handle is never a scroll.
 */
export const sheetGrab = cva(
  "sheetgrab h-[22px] grid place-items-center flex-none touch-none cursor-grab " +
    "before:content-[''] before:w-[36px] before:h-[4px] before:rounded-full before:bg-border " +
    // ON THE SIDE SHEET'S LEADING EDGE on a desktop, upright: the grip the sheet is dragged right by.
    "desk:absolute desk:z-[1] desk:inset-y-0 desk:left-0 desk:h-auto desk:w-[14px] " +
    "desk:before:w-[4px] desk:before:h-[36px]",
);

/**
 * The sheet's DRAG BAND — the grip zone the operator asked to be four times the
 * handle (E-003).
 *
 * IT OVERLAYS AND DOES NOT PUSH. `#sheetin` is the sibling immediately after
 * the handle and holds the poster, the title and the seasons; an 88px band in
 * FLOW would take 88px from a sheet already capped at `max-h-[78%]`, either
 * pushing the content down or stopping the poster scrolling. So it is absolute
 * over the top of the content, and what it costs was MEASURED rather than
 * assumed: across all five sheet states, nothing interactive sits in the top
 * 88px, so no tap is swallowed.
 *
 * IT STOPS AT THE SHEET'S EDGE. The operator arbitrated the 12px overhang away
 * on 2026-08-29: those pixels are the scrim, the scrim closes on TAP, and a tap
 * that becomes a failed drag closes nothing.
 *
 * `88px` is an arbitrary value on purpose — a grip zone is not a spacing step,
 * and the scale stops at 24px (`styles/theme.css`).
 *
 * THE CONDITION IS THE WHOLE ARBITRATION. At the top of the content a downward
 * drag is a dismissal; anywhere else it is a scroll. A sheet that opens is
 * always at the top, so the first gesture is always a dismissal and the content
 * keeps its scrolling. One condition, not a gesture engine — the full
 * press/drag/scroll arbitration is L12's.
 */
export const sheetDragBand = cva(
  // NOT ON A DESKTOP: a side sheet is dragged by its edge, and a downward pull is a scroll there.
  "absolute top-0 left-0 right-0 h-[88px] z-[1] desk:hidden",
  {
    variants: {
      // `touch-none` claims the gesture from the compositor; without it a real
      // finger is cancelled mid-drag. It may only be claimed where a drag is
      // what the gesture MEANS, which is why it rides this variant and not the
      // base — a permanent `touch-none` here would kill scrolling from the top
      // 88px of every sheet.
      atTop: {
        true: "touch-none cursor-grab",
        false: "pointer-events-none touch-auto",
      },
    },
    defaultVariants: { atTop: true },
  },
);

/** The sheet's scrolling viewport. */
export const sheetViewport = cva(
  // NO BAR HEIGHT RESERVED SINCE B-248: the sheet paints over the tab bar, so
  // there is nothing underneath for its last action to be stuck behind. The
  // bottom padding is the sheet's own, and the safe area is the frame's.
  "sheetin overflow-y-auto pt-1 px-7 pb-8",
  {
    variants: {
      docked: {
        // ITS READING OF BEFORE WHILE THE NEXT ROW'S IS OUT is dimmed, and takes no act.
        true: "flex-auto min-h-0 desk:pt-7 [&[inert]]:opacity-60",
        // The side sheet has no handle above its content (its grip is the leading edge, DECIDED 3):
        // the content keeps the room the handle gave it on a phone.
        false: "desk:pt-[calc(env(safe-area-inset-top)+var(--spacing-9))]",
      },
    },
    defaultVariants: { docked: false },
  },
);

/** What the panel beside its list says when it has no row to show. */
export const sheetNothing = cva("m-0 pt-9 text-3 text-center text-muted-foreground");

/**
 * The sheet's title. A release name holds no space: it breaks at its separators (`Breakable`) and, past
 * those, inside a token longer than the line, as a card's title does — never out of the panel's edge.
 */
export const sheetTitle = cva("sheettitle text-6 font-bold tracking-[-0.01em] mt-0 mx-0 mb-1 [overflow-wrap:anywhere]");

/**
 * The line under it. It carries a release name where the title is the medium's: no space in it,
 * so it breaks inside a token as the title does, never past the panel's edge at 390.
 */
export const sheetMeta = cva("sheetmeta text-3 text-muted-foreground mb-7 [overflow-wrap:anywhere]");

/**
 * The sheet's head.
 *
 * A head carrying a POSTER aligns to the TOP: an 84px picture next to two short
 * lines centred against it leaves the title floating in the middle of nothing.
 * It also breathes below rather than inside — against an 84px picture the same
 * 4px reads as nothing at all.
 */
export const sheetHead = cva(
  "sheethead flex gap-6 [&_.sheetmeta]:mb-3 " +
    "[&_.sheetsub]:block [&_.sheetsub]:mt-1 [&_.sheetsub]:text-3 [&_.sheetsub]:text-muted-foreground",
  {
    variants: {
      withPoster: {
        true: "withposter items-start pb-0 mb-6",
        false: "items-center pb-2",
      },
    },
    defaultVariants: { withPoster: false },
  },
);

/** The identity block inside the head. */
export const sheetIdentity = cva("sheetid min-w-0 flex-1");

/** The avatar, at the size a sheet gives it. */
export const sheetAvatar = cva("big w-[42px] h-[42px] text-6");

/**
 * The image INSIDE an avatar, and it is a variant because nothing constrained
 * it.
 *
 * An `<img>` with no rule of its own renders at its natural size — 128 px for
 * the seeded avatar — whatever box its host declares (B-138).
 *
 * `block` is not decoration here. An `<img>` is inline by default, which gives
 * it a baseline gap under it and makes `height: 100%` resolve against a line
 * box rather than the host.
 */
export const avatarImage = cva(
  "w-full h-full object-cover rounded-[inherit] block",
);

/**
 * An entry that is COMING says so instead of being absent: a menu that grows an
 * item later teaches its shape twice.
 *
 * `beside` — it follows its label, for a button stacked with centred ones: the far end otherwise.
 */
export const comingSoon = cva(
  "soon [font-size:calc(10*var(--text-unit-held))] font-bold tracking-[0.03em] py-1 px-3 rounded-full bg-muted text-muted-foreground",
  {
    // AT THE FAR END IT KEEPS ITS LINE, whatever the words beside it take: « non détenu » broke in two.
    variants: { beside: { true: "", false: "ml-auto flex-none whitespace-nowrap" } },
    defaultVariants: { beside: false },
  },
);

/** The words of an action whose mention stands at its far end: they take what the mention leaves, from the left. */
export const mentionedAction = cva("flex-1 min-w-min text-left [overflow-wrap:break-word]");

/** What an action leads to, under its words: the quieter line of the two. */
export const actionDetail = cva("block mt-1 text-2 font-normal leading-[1.4] text-muted-foreground");

/** A panel's acts two on a line (`sheetActions`). */
const PAIRED = "flex-row! flex-wrap [&>*]:flex-[1_1_40%] [&>*]:w-auto [&>*]:min-w-fit [&>[data-tone=danger]]:basis-full";

/** The sheet's actions. `secondary` separates what is not the main path. */
export const sheetActions = cva("sheetacts flex flex-col gap-3 mt-2 mx-0", {
  variants: {
    secondary: { true: "secondary mt-8 pt-7 border-t border-border", false: "" },
    // FLUSH where a section with its own space above follows: the two margins would stack.
    flush: { true: "mb-0", false: "mb-7" },
    /**
     * TWO ON A LINE where both labels hold on one, beside a list: what the panel is opened for stands under its acts.
     * Two of unequal lengths share it unequally: an even half turned away a label a few pixels longer than it.
     * One that takes away keeps a line of its own, and so does the last one left alone.
     */
    paired: {
      all: PAIRED,
      // The one the panel leads with is whole.
      afterFirst: `${PAIRED} [&>:first-child]:basis-full`,
    },
  },
  defaultVariants: { secondary: false, flush: false },
});

/**
 * A paragraph that GUIDES the reader of the application, not of the design.
 *
 * It tells the operator what a control does, what a displayed value means, or
 * what an action is about to do — in the muted tone rather than the accent,
 * because guidance is part of the page.
 */
export const guidance = cva(
  "guidance border-l-[3px] border-border bg-muted rounded-r-2 py-4 px-5 " +
    "text-2 leading-[1.5] text-foreground",
);

/**
 * A note stating a rule, set off by a rule of its own.
 *
 * `spacedAbove` — the panel's block gap above it, for a note that follows a chip (see `sheetFacts`).
 */
export const ruleNote = cva(
  "rulenote mx-0 mb-7 text-3 leading-[1.45] text-muted-foreground " +
    "border-l-2 border-border pt-1 pr-0 pb-1 pl-5",
  {
    variants: { spacedAbove: { true: "mt-7", false: "mt-0" } },
    defaultVariants: { spacedAbove: false },
  },
);

/**
 * The header's connection indicator — the dot and its word.
 *
 * `ps-dot` IS KEPT AT THE FRONT, emptied of style, because it is an identity
 * anchor (D4). The utilities are what the static markup already carried.
 */
export const connectionMark = cva(
  "ps-dot inline-flex items-center gap-3 text-3 text-muted-foreground",
);

/**
 * The dot itself — its colour IS the message.
 *
 * The colour lives in every branch and never in the base: a property a variant
 * may change does not belong in the base, or which utility wins is decided by
 * the generator's sort order rather than by the author (`ui/cva.ts`).
 */
export const connectionDot = cva(
  "ps-dot__d relative w-[8px] h-[8px] rounded-full flex-none",
  {
    variants: {
      condition: {
        connecting: "bg-muted-foreground",
        connected: "bg-success",
        // THE ONE CONDITION THAT MOVES, and it moves because it is the one
        // that is TEMPORARY: a pulse says « wait », which is exactly what
        // reconnecting asks of a reader. `lost` and `refused` are settled
        // states and a pulsing settled state would say something false.
        // `motion-safe:` and never a bare `animate-*`: under a reduced-motion
        // preference the dot is the same dot in the same warning colour, which
        // is a drawn state rather than an absence (invariant 14).
        reconnecting: "bg-warning motion-safe:animate-connection-pulse",
        lost: "bg-danger",
        refused: "bg-danger",
      },
    },
    defaultVariants: { condition: "connected" },
  },
);

/** The connection's notice over a screen as over a page, under the tab bar still: a screen hid it. */
export const connectionNoticeOverScreen = cva("[:root:has(.screen)_&]:z-[46]");

/**
 * The connection's notice, over the page's foot: what is wrong, since when, what to do.
 *
 * IT PUSHES NOTHING. In the flow under the header it moved the whole page by its height as the link was cut, and back
 * as it returned: a tap then met another act. It stands on the bottom bars instead, and the port reserves its height
 * after its last row (`--tm-notice-h`), so what it lies over scrolls clear of it. The floating « + » stays above it,
 * on the room kept at its end.
 *
 * OPAQUE: the page passes under it.
 */
export const connectionNotice = cva(
  "absolute left-0 right-0 bottom-[calc(var(--tm-bottom-bar-h,0px)+var(--tm-strip-h,0px)+var(--tm-save-bar-h,0px))] z-[29] "
    + "flex items-center gap-4 min-h-[44px] py-3 px-6 text-2 border-t border-border "
    + "[:root:has(#fab:not([hidden]))_&]:pr-[calc(var(--mq-fab-size)+2*var(--mq-fab-offset))] "
    // A desktop's « Ajouter » is in the top bar: nothing floats over the notice's end.
    + "desk:[:root:has(#fab:not([hidden]))_&]:pr-6 "
    + "desk:left-[var(--tm-rail-w)] desk:mx-auto desk:max-w-[var(--tm-column-w)] desk:border-x desk:rounded-t-4",
  {
    variants: {
      condition: {
        connecting: "bg-muted text-muted-foreground",
        connected: "bg-muted text-muted-foreground",
        reconnecting: "bg-muted text-muted-foreground",
        lost: "[background:color-mix(in_oklab,var(--color-danger)_12%,var(--color-background))] text-danger-text",
        refused: "[background:color-mix(in_oklab,var(--color-danger)_12%,var(--color-background))] text-danger-text",
      },
    },
    defaultVariants: { condition: "lost" },
  },
);

/** The notice's one action: a word in the notice's own ink, no button chrome — no bevel. */
export const connectionNoticeAction = cva("[border:0] bg-transparent p-0 [color:inherit] [font-size:inherit] underline underline-offset-2 font-semibold");

/**
 * A run's raw output, monospaced, its lines WRAPPED and broken anywhere: nothing on
 * a phone scrolls sideways, a log included (§ 12, the operator's ruling). `inPanel`
 * keeps it short enough for what follows it in a panel to stay in reach.
 */
export const runLog = cva(
  "mt-3 overflow-x-hidden overflow-y-auto whitespace-pre-wrap [overflow-wrap:anywhere] font-mono text-1 " +
    "text-foreground bg-muted rounded-2 p-4",
  {
    variants: { inPanel: { true: "max-h-[30dvh]", false: "max-h-[60dvh]" } },
    defaultVariants: { inPanel: false },
  },
);
