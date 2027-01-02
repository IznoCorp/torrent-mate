// THE FRAME'S OWN VARIANTS — the chrome, and what sits above the bar.
//
// They arrived with L15, when the tab bar, the action button, the selection
// bar and the message stopped being markup the engine wrote into. Their
// declarations are the ones `styles/legacy.css` and `index.html` carried, term
// for term.
//
// A FILE OF THEIR OWN because `variants/layout.ts` reached invariant 6's
// ceiling when they landed in it, and because they are one family: everything
// here is drawn by `app/frame.tsx` or into the slot it offers.
//
// THE IDENTITY CLASS STAYS AT THE FRONT of every string — `bottombar`, `fab`,
// `selbar`, `toast`, `show`, `ic`, `lb`, `navbadge`, `danger`. Rules select on
// them and `app/bar-height.ts` finds the bar by one; a name removed here would
// break a reader while the styling moved cleanly.
import { cva } from "../cva";
import { CURRENT_PLACE } from "./controls";

/* ── THE RANKED LIST, AND IT IS ONE LIST ─────────────────────────────
   `MODEL.md` § 2 Part 6 says the chrome owns the z-order, and that today it is
   « not a decision but an accumulation ». This is the decision. Every rank the
   frame paints is named here once, and each variant below carries its number
   with a pointer back to this list — Tailwind cannot read a constant into a
   class name, so the list is the record and the variants are the spelling.

     20  the table's header      `tableHead` (ui/variants/table.ts) · a list's zone kept over it in a screen `filterZone` (ui/variants/controls.ts)
     29  the connection's notice over a page `connectionNotice` (ui/variants/layout.ts) · the remote's strip `strip` (features/playback/remote-variants.ts)
     30  the action button        `addAction` (ui/variants/frame.ts)
     40  the shell's top bar `.topbar` (index.html) · the settings save bar `saveBar` (features/settings/variants.ts) · the drawer pinned on a desktop `drawerPinned` (ui/variants/frame.ts)
     44  the sheet beside its list `sheetBeside` (ui/variants/layout.ts)
     45  a screen                `screen` (ui/variants/layout.ts)
     46  the scrim `sheetScrim` (ui/variants/layout.ts) · the connection's notice over a screen `connectionNoticeOverScreen` (ui/variants/layout.ts)
     50  the tab bar             `tabBar` (ui/variants/frame.ts)
     51  the bottom slot's bar   `selectionBar` (ui/variants/frame.ts)
     52  the bottom sheet        `bottomSheet` (ui/variants/layout.ts)
     53  the scrim under the menu `drawerScrim` (ui/variants/layout.ts)
     54  the drawer `drawer` (ui/variants/frame.ts) · the install proposal `.installbar` (index.html) · the offer of notifications `offerBar` (ui/variants/notice.ts)
     55  the scrim under a confirmation `dialogScrim` (ui/variants/layout.ts)
     56  the confirmation        `dialog` (ui/variants/frame.ts)
     57  the message             `messageHost` (ui/variants/frame.ts)
     60  the popover `popover` (ui/variants/frame.ts) · the skip link `.skip-link` (styles/base.css) · the sign-in gate `.loginscreen` (styles/base.css, the entry block)
     70  the splash `.splash` (styles/base.css, the entry block)

   EVERY ENTRY NAMES ITS FILE, which is what makes the claim above readable by something other than a
   person: `scripts/csstokens_ranks.py` parses these lines against every `z-index` and `z-` utility the
   maquette declares — stylesheets, sources, the shell's markup — and refuses BOTH a rank this list does
   not name and a rank it names that nothing declares any more. The claim was false for six ranks a
   finger meets, two of them (`.topbar`, `.installbar`) in `index.html` and in no finding at all: the arm
   found those on its first run. A stacking detail local to one box is not a frame rank; it is named in
   that arm's own table, with its reason.

   THE MESSAGE IS THE ANSWER TO A VERB, so it ranks above every layer a verb is
   pressed from: a screen, the bottom slot's bar, the bottom sheet, the drawer
   and the confirmation. It used to be 49 — under the sheet — so a verb pressed
   in a panel spoke a sentence painted beneath the panel that caused it, and
   the operator saw nothing (B-381). Above the confirmation too, because a
   confirmed act is answered after the confirmation has closed and, while one
   is still open, what it answers must not hide under it. Below the popover,
   which carries facts and no verb, and below the sign-in gate and the splash,
   which cover everything by definition. `app/focus.ts` leaves the message out
   of the background it marks `inert`, for the same reason: a message a finger
   cannot close is a control that does nothing.

   AND THE MESSAGE HAS TWO POSITIONS FOR ITS ONE RANK. A rank decides what is
   painted where two layers meet; it cannot keep them from meeting. The sheet
   and the confirmation anchor their own controls along the bottom band — the
   sheet's actions, the confirmation's buttons — which is where the message sat,
   so ranked above them it lay OVER them: the boot hint over the action a finger
   was going for, a verb's answer over the next verb of the same layer. So the
   message is at the top while a layer is open, and at the bottom otherwise.
   A SCREEN keeps its way out in a bar along ITS top, so there the top position
   is below that bar. `messageHost`'s `edge` says which.

   THE BOTTOM SHEET USED TO BE 47 — under the tab bar (B-248), so it rose BEHIND
   the chrome and reserved the bar's height in its own body. It is 52: above the
   bar and above the slot's own bar, below the drawer and the confirmation. The
   anchoring is unchanged — it still rises from the screen's bottom edge — and
   what went with the rank is the padding that compensated the overlap.

   THE CONFIRMATION USED TO BE 48 — under the tab bar (B-237), so a delete
   confirmation opened with four tappable tabs painted over its lower edge, on a
   layer declaring `aria-modal="true"`. It is 56 now: above the drawer it can be
   opened from, above the selection bar it is usually opened from, and below the
   sign-in gate, which covers everything by definition. */

/* ── The tab bar ─────────────────────────────────────────────────────
   The bottom bar was an empty `<nav>` the engine filled on every render, and
   its styling was seven rules of `styles/legacy.css`. Both moved here with the
   component (L15): the rules are the same declarations written as utilities,
   term for term.

   THE IDENTITY CLASSES STAY AT THE FRONT — `bottombar`, `ic`, `lb`,
   `navbadge`. `app/bar-height.ts` finds the bar by `.bottombar` (R84's one
   publisher) and rules select the badge by `.navbadge`; a name removed here
   would break a reader while the styling moved cleanly. */
export const tabBar = cva(
  "bottombar fixed inset-x-0 bottom-0 z-50 flex border-t border-border "
    + "bg-sidebar pb-[env(safe-area-inset-bottom)] md:hidden",
  {
    variants: {
      // SELECTION MODE HIDES THE BAR, and it is read from the store rather
      // than from `html.selecting` — the class the engine used to toggle for
      // this one rule. A mode is state, and state lives in one place (D-L15-3).
      selecting: { true: "hidden", false: "" },
      // ONE PAGE, OR NONE, DRAWS NO BAR (R232, OPEN 7 = A).
      empty: { true: "hidden", false: "" },
    },
    defaultVariants: { selecting: false, empty: false },
  },
);

/* `px-0`: a button arrives with the browser's inline padding, which cut a label at 320 px. */
export const tabBarButton = cva(
  "flex min-h-[44px] min-w-0 flex-1 basis-0 flex-col items-center justify-center px-0 "
    + "gap-2 py-4 [font-size:min(calc(12*var(--text-unit-held)),4vw)] [border:0] bg-transparent text-muted-foreground "
    + "transition-[color] duration-150 ease-standard",
  {
    variants: { current: { true: "text-primary-text", false: "" } },
    defaultVariants: { current: false },
  },
);

/* The icon's box, and it is `position: relative` for ONE reason: the badge is a
   CORNER SUPERSCRIPT on it, never a third flow child, which would make the tab
   taller. */
export const tabBarIcon = cva("ic relative inline-flex");

export const tabBarIconDrawing = cva("w-[20px] h-[20px] flex-none");

export const tabBarLabel = cva("lb overflow-hidden text-ellipsis whitespace-nowrap max-w-full");

/* ── The action button ───────────────────────────────────────────────
   Anchored to the frame's bottom-right corner, ABOVE the published bar height
   and never at a distance to an edge. Its classes came verbatim from
   `index.html`, where the button was static markup the engine toggled.

   NAMED FOR ITS `data-part`, `shell/add-action`, because `actionButton` was
   already taken in `ui/variants/controls.ts` by the panel's own full-width
   button — two different things, and the barrel re-exports both. */
export const addAction = cva(
  "fab absolute right-[var(--mq-fab-offset)] bottom-[calc(var(--tm-bottom-bar-h,0px)+var(--tm-strip-h,0px)+var(--mq-fab-offset))] "
    + "w-[var(--mq-fab-size)] h-[var(--mq-fab-size)] rounded-full [border:0] bg-primary text-primary-foreground "
    + "grid place-items-center [box-shadow:var(--mq-shadow-fab)] z-30 "
    // A LABELLED BUTTON IN THE TOP BAR on a desktop (choice 1A): it floats no more.
    + "desk:static desk:flex desk:items-center desk:gap-3 desk:w-auto desk:h-[36px] desk:rounded-3 desk:px-6 "
    + "desk:text-4 desk:font-semibold desk:whitespace-nowrap desk:[box-shadow:none]",
);

export const addActionDrawing = cva("w-[23px] h-[23px] desk:w-[16px] desk:h-[16px]");

/** The button's word, which a phone's round « + » has no room for. */
export const addActionWord = cva("hidden desk:inline");

/* ── The bottom slot's first occupant: the library's selection bar ───
   Its five rules came from `styles/legacy.css`, where they lived because the
   engine created the node. It is `position: absolute` against the frame
   and z-51 — ABOVE the tab bar, which is z-50, because it replaces it for the
   duration of a selection. */
export const selectionBar = cva(
  "selbar absolute left-0 right-0 bottom-0 z-[51] flex items-center gap-5 "
    + "pt-5 px-7 pb-[calc(env(safe-area-inset-bottom)+var(--spacing-5))] "
    + "bg-popover border-t border-border "
    // SPANNING THE COLUMN ONLY on a desktop (DECIDED 7 = B): « Annuler » and « Supprimer » within
    // one glance, beside the pinned menu, never across the window.
    + "desk:left-[var(--tm-rail-w)] desk:mx-auto desk:max-w-[var(--tm-column-w)] "
    + "desk:border-x desk:rounded-t-4",
);

export const selectionCaption = cva("n text-3 font-semibold");

/* A PROPERTY A VARIANT MAY CHANGE DOES NOT BELONG IN THE BASE, and this variant
   is where that rule was learned the hard way (`ui/cva.ts` says it; an
   adversarial reader found it said here too, and false). The base carried
   `bg-transparent` and the `danger` branch `bg-danger-fill`: two utilities of
   the SAME specificity, so the one the generator emits LAST wins — and Tailwind
   emits colour utilities alphabetically, so `transparent` always follows
   `danger-fill`. The destructive button rendered TRANSPARENT with white text:
   legible on the dark ground, white on white under `data-theme="light"`, which
   is contrast 1.00 — the « invisible ink » failure the drawer's own comment
   records, arrived at from the other end.

   The residue's two rules did not have this problem: `.selbar button.danger`
   (0,2,1) beat `.selbar button` (0,1,1) by specificity, always.

   So the three properties a tone decides — background, border colour, text
   colour — are declared per TONE and never in the base. Nothing then depends on
   the order two utilities happen to be emitted in. */
export const selectionAction = cva(
  "border text-3 font-semibold py-4 px-6 rounded-3 min-h-[44px]", // a thumb's floor (B-550)
  {
    variants: {
      tone: {
        // `danger` is the identity class the residue used and rules select on.
        danger: "danger bg-danger-fill border-danger-fill text-white ml-auto "
          + "disabled:opacity-45",
        neutral: "bg-transparent border-border text-foreground",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

/* ── The message ─────────────────────────────────────────────────────
   Its box came verbatim from `index.html`, where the element was static markup
   the engine wrote into. `show` is the identity class the residue's one rule
   used and rules still select; what it MEANT — opaque, visible, at rest — is
   here now, so the residue keeps nothing. Rank 57 — see the ranked list at the
   top of this file for why it is above every layer a verb is pressed from. */
export const messageHost = cva(
  "toast absolute left-[14px] right-[14px] z-[57] flex items-center gap-5 "
    + "bg-popover border border-border rounded-3 py-5 px-6 text-3 "
    + "[box-shadow:var(--mq-shadow-toast)] duration-200 ease-standard "
    // ON THE READING COLUMN on a desktop (DECIDED 1): beside the pinned menu, never under it.
    + "desk:left-[calc(var(--tm-rail-w)+14px)] desk:mx-auto "
    + "desk:max-w-[calc(var(--tm-column-w)-28px)] "
    // OFF THE SCROLL INDEX'S BAND wherever one is drawn (`variants/scroll-index.ts`, 28 px at the column's end):
    // « Trié par A → Z » lay over its last letters. On a desktop the column's own ends move in, the message centred.
    + "[:root:has([data-part=scroll-index])_&]:right-[36px] "
    // AND ON THE LIST where the panel stands beside it.
    + "desk:[:root:has([data-split=panel])_&]:right-[calc(var(--tm-sheet-w)+14px)] "
    + "desk:[:root:has([data-part=scroll-index])_&]:max-w-[calc(var(--tm-column-w)-72px)]",
  {
    variants: {
      // WHERE IT IS PLACED — the ranked list above says why it moves at all.
      // At the bottom, above the published bar height, as it always was. At the
      // TOP while a layer is open: below the safe area and over the page's own
      // header, which that layer has already made background — and, when the
      // layer on top is a SCREEN, below that screen's own bar, whose reach
      // `app/layer-presence.ts` measures and publishes. The bar holds the
      // screen's « Retour », and a message over it made the way out a control
      // that did nothing. Same width, same type, same rank; only the edge it is
      // measured from changes. AND ABOVE THE SAVE BAR while it shows: its height
      // is published beside the tab bar's (`app/bar-height.ts`), zero when it is
      // not drawn, and a message measured from the tab bar alone lay over
      // « Enregistrer » — the tap did nothing for its five seconds (B-317).
      edge: {
        bottom: "bottom-[calc(var(--tm-bottom-bar-h,0px)+var(--tm-strip-h,0px)+var(--tm-save-bar-h,0px)+16px)]",
        top: "top-[calc(max(env(safe-area-inset-top),var(--tm-screen-bar-bottom,0px))+16px)] "
          // ON A DESKTOP NOTHING HOLDS A VERB ALONG THE COLUMN'S FOOT while a layer is open — the
          // sheet is at the side (DECIDED 3), the confirmation centred and bounded — so the message
          // stays at the foot, beside the side sheet rather than over its head.
          + "desk:top-auto desk:bottom-[16px] "
          + "desk:[:root:has(#sheet[data-open])_&]:right-[calc(var(--tm-sheet-w)+16px)]",
      },
      shown: {
        true: "show opacity-100 visible transition-[opacity,transform]",
        // B-249's idiom, on the CLOSED state only — see `sheetScrim` in
        // `ui/variants/layout.ts` for both halves of the reason.
        false: "opacity-0 invisible [transform:translateY(14px)] "
          + "transition-[opacity,transform,visibility] "
          + "[transition-delay:0s,0s,200ms]",
      },
    },
    defaultVariants: { edge: "bottom", shown: false },
  },
);

export const messageClose = cva(
  "ml-auto [border:0] bg-transparent text-muted-foreground w-[24px] h-[24px] "
    + "grid place-items-center flex-none",
);

/* THE UNDO WAS AN INLINE STYLE inside an `innerHTML` string — the one write of
   the nineteen a formatter could have hidden from the inventory command. Its
   five declarations are here, and the control is a real child. */
export const messageUndo = cva(
  "[border:0] bg-transparent text-primary-text font-bold pt-0 pr-0 pb-0 pl-[10px]",
);

/* ── The drawer ──────────────────────────────────────────────────────
   Eleven rules of `styles/legacy.css` and the `<aside>`'s own utilities from
   `index.html`, together at last: the engine wrote the drawer's children and
   the document declared its box, so its styling stood in two places. */
export const drawer = cva(
  "drawer absolute inset-y-0 left-0 right-auto w-[288px] max-w-[86%] z-[54] "
    + "bg-sidebar border-r border-border flex flex-col "
    + "duration-300 ease-standard touch-pan-y "
    + "[&_a]:select-none [&_a]:[-webkit-user-drag:none]",
  {
    variants: {
      open: {
        true: "open [transform:none] visible transition-[transform]",
        // B-249's idiom, on the CLOSED state only.
        false: "[transform:translateX(-100%)] invisible "
          + "transition-[transform,visibility] [transition-delay:0s,300ms]",
      },
    },
    defaultVariants: { open: false },
  },
);

/**
 * The same drawer PINNED ON A DESKTOP (DECIDED 2): it stays beside the content, at the width the
 * reader chose (`--tm-rail-w`, open or folded to its icons), never over a scrim. A variant of its
 * own because it carries a rank of its own — 40, the header's, so a sheet's or a confirmation's
 * scrim covers it as it covers the page — and the ranked list records one rank per name.
 */
export const drawerPinned = cva(
  "desk:[transform:none] desk:visible desk:transition-none desk:z-40 "
    + "desk:w-[var(--tm-rail-w)] desk:max-w-none",
);

export const drawerHead = cva(
  "dh flex items-center gap-4 "
    + "pt-[calc(env(safe-area-inset-top)+var(--spacing-7))] px-7 pb-7 "
    + "border-b border-border text-5 font-semibold tracking-[-0.01em] "
    // PINNED, THE MENU IS A WINDOW'S HEIGHT AND NO MORE: at 1024 × 768 its entries, the appearance and
    // the served identity are all seen unscrolled (the desktop reader, 2026-10-01: « Comptes » sat
    // under the appearance at 1280 × 800). A pointer needs no 44 px row, so the pinned menu takes a
    // denser rhythm — here, on the group titles and on the entries; the phone's drawer is untouched.
    + "desk:pt-5 desk:pb-5 desk:h-[var(--tm-head-h)]",
  // FOLDED, the head holds the one control that unfolds it, centred in the bar.
  { variants: { collapsed: { true: "desk:justify-center desk:px-0", false: "" } },
    defaultVariants: { collapsed: false } },
);

/** The brand in the head — gone from the folded bar, which is icons only. */
export const drawerBrand = cva("flex items-center gap-4", {
  variants: { collapsed: { true: "desk:hidden", false: "" } },
  defaultVariants: { collapsed: false },
});

/** The control that folds the pinned menu to its icons and unfolds it — a desktop's only. */
export const drawerRailToggle = cva(
  "hidden desk:inline-flex ml-auto w-[44px] h-[44px] flex-none items-center justify-center "
    + "rounded-2 [border:0] bg-transparent text-muted-foreground",
  { variants: { collapsed: { true: "desk:ml-0", false: "" } }, defaultVariants: { collapsed: false } },
);

/* THE SCROLL RESTS ON A GROUP'S START, never inside one. The appearance and the footer are pinned
   under this region, so what is left for the navigation is short, and a scroll free to stop anywhere
   stopped with a group's heading at the cut and its entries below it — the menu then ended on a
   heading that named nothing (B-712). `snap-mandatory` on the groups' start keeps heading and
   entries together; the end of the scroll is always reachable, so the last group is never cut. The scroll
   padding is the region's own, so the first group rests at 0 and the menu never opens already scrolled. */
export const drawerNavigation = cva(
  "flex-1 min-h-0 overflow-y-auto flex flex-col gap-2 p-4 scroll-pt-4 snap-y snap-mandatory",
);

/* THE SEPARATOR IS A SIBLING RULE, and it stays one. `.grp + .grp` is what
   draws the line between two groups; expressing it per element would mean the
   FIRST group carrying a line it must not have.
   A group whose heading is not seen whole above the navigation's cut carries `data-unruled`
   (`app/drawer-rules.ts`): its line turns transparent, keeping its width, so it never
   doubles the appearance's line on the cut with a band of nothing between them.
 */
export const drawerGroup = cva(
  "grp snap-start [.grp+&]:border-t [.grp+&]:border-border [.grp+&]:mt-3 [.grp+&]:pt-5 "
    + "[.grp+&[data-unruled]]:border-transparent",
);

/*
 * The appearance group, which sits outside the navigation: it takes the navigation's own inset, so
 * its heading starts where every group's does and its line spans what theirs span — as a MARGIN, so
 * the border is inset with it — and a bottom padding of its own, so the control does not rest on the
 * footer's border (B-711).
 *
 * IT DRAWS ITS OWN SEPARATOR. It follows `<nav>`, not a `.grp`, so the sibling rule never reaches it:
 * it had no line at any width, and the one seen above it at 1280 × 800 was the next navigation group's,
 * peeking above the scroll's cut. The line sits on the navigation's cut, and only the line
 * is added: every pixel taken here comes off the navigation, whose last entry already ends on the cut
 * at 1024 × 768, and which a phone on its side leaves barely an entry tall (`drawer_gaps.py` point 4
 * went red under the groups' own `pt-5`). The heading's own top padding keeps it off the line.
 */
export const drawerAppearance = cva("mx-4 pb-6 border-t border-border");

/** The appearance selector, under its heading and aligned with it. As wide as its
 *  choices: stretched to the menu, its track ran on past the last one. */
export const drawerAppearanceSwitch = cva("mx-6 w-fit");

export const drawerGroupTitle = cva(
  "sect pt-5 px-6 pb-2 text-1 font-medium uppercase tracking-[0.08em] "
    + "text-muted-foreground desk:pt-3",
  { variants: { collapsed: { true: "desk:hidden", false: "" } }, defaultVariants: { collapsed: false } },
);

/** What the folded bar does not draw: the appearance and the served identity, one unfold away. */
export const drawerUnfoldedOnly = cva("unfolded-only", {
  variants: { collapsed: { true: "desk:hidden", false: "" } },
  defaultVariants: { collapsed: false },
});

/** An entry's word — read aloud, and shown as the pointer's tooltip, when the bar is folded. */
export const drawerEntryLabel = cva("entry-label", {
  variants: { collapsed: { true: "desk:sr-only", false: "" } },
  defaultVariants: { collapsed: false },
});

export const drawerEntry = cva(
  "flex items-center gap-6 min-h-[44px] py-4 px-6 rounded-3 text-4 text-foreground "
    + "desk:min-h-[36px] desk:py-3",
  {
    variants: {
      current: {
        // « YOU ARE HERE » IS THE BRAND COLOUR ON THE LABEL — the same mark the
        // bottom bar uses, so one interface has one way of saying it. The row
        // also carries a surface, because a list is scanned and its current row
        // has to be found without reading five labels; that surface is a TINT
        // of the mark, never the mark itself. Painting the mark as the
        // background left the label exactly the colour of what it sat on:
        // contrast 1.00, a label written in invisible ink.
        true: CURRENT_PLACE,
        false: "",
      },
      // FOLDED TO ITS ICON on a desktop: the row centres it, and its count rides the icon's
      // corner (`drawerEntryCountFolded`).
      collapsed: { true: "desk:relative desk:justify-center desk:px-0", false: "" },
    },
    defaultVariants: { current: false, collapsed: false },
  },
);

/** Where the count sits when the bar is folded: the icon's corner, as on the tab bar. */
export const drawerEntryCountCollapsed = cva("desk:absolute desk:top-[2px] desk:right-[4px] desk:ml-0");

export const drawerEntryDrawing = cva("w-[20px] h-[20px] flex-none");

/* Its left edge is the group titles': the navigation's padding plus the title's own. */
export const drawerIdentity = cva(
  "ver border-t border-border pt-6 pr-7 pl-[calc(var(--spacing-4)+var(--spacing-6))] "
    + "pb-[calc(env(safe-area-inset-bottom)+var(--spacing-6))]",
);

export const drawerIdentityLabel = cva(
  "vt text-2 text-muted-foreground uppercase tracking-[0.06em] font-semibold",
);

export const drawerIdentityPrimary = cva("vv text-7 font-bold mt-1");

export const drawerIdentitySecondary = cva(
  "vc [font-family:ui-monospace,Menlo,monospace] text-2 text-muted-foreground mt-1",
);

/* ── The confirmation dialog ─────────────────────────────────────────
   Its rules were `styles/legacy.css`'s because the engine wrote its markup:
   the box, the two typographic rules, the action row, the three button tones,
   the simulation notice, the manifest and the warning. They are here now.

   THE RANK IS 56 SINCE B-237, and the ranked list at the top of this file is
   where that is decided. It was 48 — under the tab bar's 50 — so a delete
   confirmation opened with four tappable tabs painted over its lower edge. */
export const dialog = cva(
  "dlg absolute z-[56] bg-popover border-border [box-shadow:var(--mq-shadow-dlg)] duration-200 ease-standard ",
  {
    variants: {
      open: {
        true: "open opacity-100 visible transition-[opacity,transform]",
        // B-249's idiom, on the CLOSED state only.
        false: "opacity-0 invisible transition-[opacity,transform,visibility] [transition-delay:0s,0s,200ms]",
      },
      size: {
        // A CONFIRMATION READS AS ONE on a desktop (DECIDED 1): the sign-in card's bounded width, centred.
        regular: "left-[16px] right-[16px] top-1/2 border rounded-4 p-7 desk:mx-auto desk:max-w-[480px]",
        // A CONFIRMATION THAT SHOWS A CONTENT takes the whole phone, edge to edge, and opens large
        // on a desktop: nearly the whole height and most of the width, so a text aligned in columns
        // (an NFO, a MediaInfo report) reads without its lines wrapping. The operator's rule on
        // content windows overrides DECIDED 1's bounded width here. Its body scrolls between the
        // heading and the buttons.
        full: "inset-0 flex flex-col p-7 pt-[max(var(--spacing-7),env(safe-area-inset-top))] "
          + "pb-[max(var(--spacing-7),env(safe-area-inset-bottom))] "
          + "desk:inset-y-[5%] desk:inset-x-[5%] desk:mx-auto desk:max-w-[1100px] desk:border desk:rounded-4",
      },
    },
    compoundVariants: [
      { size: "regular", open: true, class: "[transform:translateY(-50%)_scale(1)]" },
      { size: "regular", open: false, class: "[transform:translateY(-50%)_scale(0.96)]" },
      { size: "full", open: true, class: "[transform:scale(1)]" },
      { size: "full", open: false, class: "[transform:scale(0.96)]" },
    ],
    defaultVariants: { open: false, size: "regular" },
  },
);

/* The scrolling part of a full confirmation: it takes what the heading and the buttons leave. */
export const dialogBody = cva("flex-1 min-h-0 overflow-y-auto overscroll-contain mb-5");

export const dialogFacts = cva("mb-5");

export const dialogFact = cva("py-2 border-b border-border last:border-b-0");

export const dialogFactHeading = cva("m-0 text-3 font-bold text-foreground [overflow-wrap:anywhere]");

export const dialogFactLabel = cva("m-0 text-2 text-muted-foreground [overflow-wrap:anywhere]");

export const dialogFactValue = cva("m-0 text-3 font-semibold text-foreground [overflow-wrap:anywhere]");

export const dialogExcerpt = cva(
  "m-0 mt-2 p-4 rounded-2 border border-border leading-[1.45] text-foreground whitespace-pre-wrap [overflow-wrap:anywhere]",
  {
    variants: { columns: { true: "font-mono text-1", false: "text-2" } },
    defaultVariants: { columns: false },
  },
);

export const dialogHeading = cva("mt-0 mx-0 mb-4 text-5 font-bold");

/* `color` WAS THE FOURTH DECLARATION and it was dropped in the move: the residue
   read `.dlg p { margin; font-size; line-height; color: var(--color-muted-foreground) }`
   and three of the four were restated. So a confirmation's explanatory
   sentence read at full foreground weight, the same weight as its heading, and
   nothing said so.
   A RELEASE NAME IS ONE WORD with no break in it (« Fichiers publiés : … »): it
   breaks where it must, like a card's title, never past the dialog's edge. */
export const dialogParagraph = cva(
  "mt-0 mx-0 mb-5 text-3 leading-[1.45] text-muted-foreground [overflow-wrap:anywhere]",
);

export const dialogManifest = cva(
  "manifest list-none mt-0 mx-0 mb-5 p-0 text-3",
  {
    // UNFOLDED, THE LIST SCROLLS IN ITS OWN ROOM: the confirmation is centred and has no scroll of its own, and forty
    // names would push its heading and its buttons off the screen. Its lower edge is drawn: a list cut between two
    // lines would read as ending there.
    variants: { unfolded: { true: "max-h-[38dvh] overflow-y-auto overscroll-contain border-b-2 border-border", false: "" } },
    defaultVariants: { unfolded: false },
  },
);

export const dialogFold = cva(
  "w-full min-h-[44px] py-2 px-0 bg-transparent border-0 text-left text-3 font-semibold text-primary-text",
);

export const dialogManifestEntry = cva(
  "flex gap-4 py-2 px-0 border-b border-border text-muted-foreground last:border-b-0",
);

export const dialogManifestValue = cva(
  "text-foreground font-semibold ml-auto whitespace-nowrap",
);

export const dialogWarning = cva(
  "warnbox "
    + "[border:1px_solid_color-mix(in_oklab,var(--color-warning)_45%,transparent)] "
    + "[background:color-mix(in_oklab,var(--color-warning)_8%,transparent)] "
    + "rounded-2 py-4 px-5 text-3 leading-[1.45] mb-5 [&_b]:text-warning-text",
);

export const dialogActions = cva("dlgacts flex flex-col gap-3");

/* THE UNION OF TWO RESIDUE RULES, resolved the way the cascade resolved them.
   `.dlgbtn` was declared twice in `styles/legacy.css`: once on its own and once
   as the fifth name of the action-button system the engine emits. Both were
   unlayered, so the LATER rule won property by property — which is why the
   padding here is `py-5 px-6` and not the `p-5` the first rule asked for. A
   variant carrying only one of the two would have rendered identically (the
   residue won over utilities) and disagreed with it, which is exactly the
   drift R80 was written to catch, and caught. */
export const dialogButton = cva(
  "dlgbtn flex items-center justify-center gap-4 w-full min-h-[44px] py-5 px-6 "
    + "rounded-3 text-4 font-semibold text-center border",
  {
    variants: {
      // THE SAME RULE AS `selectionAction` ABOVE, for the same measured reason:
      // background, border colour and text colour are what a tone DECIDES, so
      // none of them sits in the base. Two of the three happened to fall the
      // right way here by alphabet — `text-muted-foreground` after
      // `text-foreground`, `border-transparent` after `border-border` — which
      // is luck, not a rule, and the third did not.
      tone: {
        danger: "danger bg-danger-fill border-danger-fill text-white",
        // The action button's own `panelAction` colours (`variants/controls.ts`):
        // its filled primary, and its danger OUTLINE — a destructive act offered
        // beside a save, which is the confirmation's first choice (C1).
        primary: "primary bg-primary border-primary text-primary-foreground",
        dangerOutline: "danger bg-transparent border-border text-danger",
        ghost: "ghost bg-transparent border-transparent text-muted-foreground",
        neutral: "bg-transparent border-border text-foreground",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

/* ── The episode popover ─────────────────────────────────────────────
   `position: fixed` and rank 60 — see the ranked list at the top of this file.
   Its two rules were `styles/legacy.css`'s because the engine created the node
   per open; the LAYER is a component now and its CONTENT is still a producer's
   (Part 12, L19), handed over as facts. */
export const popover = cva(
  "eppop fixed z-[60] w-[220px] rounded-2 border border-primary bg-popover "
    + "py-4 px-6 text-3 leading-[1.45] text-foreground "
    + "[box-shadow:var(--mq-shadow-toast)]",
);

export const popoverTitle = cva(
  "block text-2 text-muted-foreground font-semibold mb-1",
);
