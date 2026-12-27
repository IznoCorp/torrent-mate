// WHAT THE OPERATOR TOUCHES — buttons, switches, options, filters and tabs.
//
// ONE OF THE THREE FILES `ui/variants.ts` RE-EXPORTS. They were one module
// until it reached 518 lines against a ceiling of 400 (invariant 6). The split
// follows a SUBJECT, and the barrel keeps every call site unchanged.
import { cva } from "../cva";

/**
 * « YOU ARE HERE », the one way the interface says it on an entry that chooses a
 * place: the brand colour on the label, on a tint of it. The side menu's current
 * entry (`drawerEntry`) and a sheet's menu entry for the page one is on
 * (`actionButton`'s `current` tone, B-675) both wear THIS string, so the two
 * menus cannot say it two ways. The surface is a TINT of the mark, never the mark
 * itself: painting the mark as the background left the label exactly the colour
 * of what it sat on — contrast 1.00, a label in invisible ink.
 */
export const CURRENT_PLACE =
  "[background:color-mix(in_oklab,var(--color-primary)_14%,transparent)] text-primary-text font-semibold";

/**
 * ONE ACTION-BUTTON SYSTEM.
 *
 * Every full-width action has its content CENTRED. The shipped component
 * left-aligned sheet rows like a menu; the product decision is the opposite,
 * and a product decision outranks the original component.
 *
 * ONE SCALE PER KIND OF ASK, AND THE SET IS CLOSED — see `size` below.
 * A screen's own action is height 44 — the touch target — radius 8, weight
 * 600, 13px. Before this rule, heights ranged from 35 to 45px depending on the
 * surface, and the same gesture did not look the same in two places, which is
 * exactly what « uniform » means. The set being closed is the other half of
 * that sentence: a button nobody can hand an arbitrary size to cannot drift
 * back into a thirty-fifth height.
 *
 * A button carrying an ICON is left-aligned instead, and that is held by a
 * `:has()` rule in the base layer rather than by a variant: it follows
 * STRUCTURE, so nobody has to remember to add a label.
 */
export const actionButton = cva(
  "flex items-center justify-center gap-4 w-full rounded-3 font-semibold text-center disabled:opacity-50",
  {
    variants: {
      /**
       * THE SIZES A BUTTON IS ALLOWED TO HAVE, and there are two.
       *
       * A button is a COMPONENT, and a component that accepts any size is a
       * class attribute with a factory in front of it. The operator asked for
       * the opposite in as many words, so the set is closed here and the type
       * is what closes it: a size outside this object is a compile error at
       * the call site, not a convention someone has to remember.
       *
       * EVERY BRANCH IS A STRING LITERAL, and that is not a style. A shared
       * constant, or a template built from one, makes the branch unreadable to
       * `harness/factories.py`, which reads a factory through its literals and
       * says so when it cannot. That
       * lesson was paid for once already, at the price of a gate quieted
       * rather than passed.
       *
       * `screen` is what a SCREEN asks the operator to do: the one scale every
       * primary action shares, 44 px of touch target. `footer` is what a LIST
       * offers once it runs out — smaller, because it is read after the
       * reading rather than competing with it.
       *
       * THE ICON SIZE IS PART OF THE SIZE, in the branch that needs it. An
       * `<svg>` with no size does not come out unstyled: it falls back to the
       * replaced-element default and is then stretched by the flex box —
       * measured at 227 px inside a 245 px-tall button, which is what the
       * operator was looking at. `screen`'s icons are sized by the base
       * layer's `.sact / .cfoot / .mediaadd` descendant rules, which every
       * surface drawing one already wears; `footer` wears no such class, so
       * it carries its own and does not depend on the residue to be legible.
       */
      size: {
        screen: "min-h-[44px] py-5 px-6 text-4",
        footer:
          "min-h-[40px] p-4 text-3 " +
          "[&>svg]:w-[16px] [&>svg]:h-[16px] [&>svg]:flex-none",
      },
      /**
       * WHAT THE BUTTON IS, and the identity class it wears in front.
       *
       * `panelAction` is an action inside a panel or a screen's action list
       * (`sact`); `cardFoot` is the option a card or a list offers at its foot
       * (`cfoot`); `add` takes a medium in (`mediaadd`); `submit` sends a form
       * (`btnprimary`). The class stays because rules select it — the base
       * layer's icon rules among them — and it is the name the interface
       * reads.
       */
      kind: {
        panelAction: "sact border",
        cardFoot: "cfoot mt-4 border",
        add: "mediaadd border",
        submit: "btnprimary flex-none [border:0]",
      },
      /**
       * ITS TONE. The tone class is kept for the same reason as the kind's.
       *
       * THE COLOURS ARE NOT HERE, they are in `compoundVariants` below, one
       * entry per kind and tone, and each entry carries all of them. Tailwind
       * orders two utilities setting the same property by their NAME, so a
       * plain border written in the kind and a tone's border written here would
       * be decided by the alphabet — `border-border` sorts before
       * `border-primary` and would lose to it whatever the tone said.
       */
      tone: {
        plain: "",
        primary: "primary",
        danger: "danger",
        solid: "solid",
        owned: "owned",
        done: "done",
        // A MENU'S ENTRY FOR THE PAGE ONE IS ALREADY ON (B-675): still offered —
        // its tap closes the menu, as the side menu's does — and marked.
        current: "current",
      },
    },
    compoundVariants: [
      {
        kind: "panelAction",
        tone: "plain",
        class: "border-border bg-transparent text-foreground [&_svg]:text-muted-foreground",
      },
      {
        kind: "panelAction",
        tone: "danger",
        class: "border-border bg-transparent text-danger [&_svg]:text-muted-foreground",
      },
      {
        kind: "panelAction",
        tone: "primary",
        class: "border-primary bg-primary text-primary-foreground [&_svg]:text-primary-foreground",
      },
      { kind: "panelAction", tone: "current", class: `border-border ${CURRENT_PLACE} [&_svg]:text-primary-text` },
      { kind: "cardFoot", tone: "plain", class: "border-primary bg-transparent text-primary-text" },
      { kind: "cardFoot", tone: "solid", class: "border-primary bg-primary text-primary-foreground" },
      // The action is still offered, but it will REPLACE something already
      // owned — the tone says so before the dialog does.
      { kind: "cardFoot", tone: "owned", class: "border-warning bg-transparent text-warning" },
      { kind: "add", tone: "plain", class: "border-primary bg-primary text-primary-foreground" },
      // Carried out, and it stays readable and in place: the receipt for the
      // tap, not a button that vanished.
      { kind: "add", tone: "done", class: "border-border bg-transparent text-muted-foreground" },
      { kind: "submit", tone: "plain", class: "bg-primary text-primary-foreground" },
    ],
    defaultVariants: { size: "screen", tone: "plain" },
  },
);

/**
 * The switch — FIXED dimensions, always the same.
 *
 * A « Oui/Non » chip inside a flex row took the label's height
 * (`align-items: stretch`) and changed width with the word, so two identical
 * toggles had different sizes depending on the section. A switch also states
 * its value through its SHAPE, not only through a word — hence the knob, drawn
 * as an `::after` and moved by a transform.
 *
 * The checked state reads `aria-checked`, which is already there for assistive
 * technology.
 */
export const toggleSwitch = cva(
  "switch flex-none self-center relative w-[46px] h-[28px] min-h-[28px] p-0 " +
    "rounded-full border border-border bg-muted " +
    "transition-[background-color,border-color] duration-200 ease-standard " +
    "after:content-[''] after:absolute after:top-[2px] after:left-[2px] " +
    "after:w-[22px] after:h-[22px] after:rounded-full after:bg-muted-foreground " +
    "after:transition-[transform,background-color] after:duration-200 after:ease-standard " +
    "aria-checked:bg-primary aria-checked:border-primary " +
    "aria-checked:after:[transform:translateX(18px)] aria-checked:after:bg-primary-foreground " +
    "disabled:opacity-50",
);

/**
 * A settings row.
 *
 * It does not stretch: the label can wrap without dragging the control with it.
 */
export const settingRow = cva("setting items-start [&>span:first-child]:pr-2");

/** A group of options. */
export const optionList = cva("optlist flex flex-col gap-3");

/**
 * One option.
 *
 * SHAPE STATES THE RULE: a circle means one choice, a square means several.
 * Identical pills for both said nothing, and their width followed the word
 * length, so two options of the same group had different sizes. The row is
 * full width here: every option is identical, in every group.
 *
 * Checked is read from `aria-checked`, which is already there for assistive
 * technology.
 */
export const option = cva(
  // `group` so the MARK inside can read this row's `aria-checked` — the
  // attribute is already there for assistive technology, and a second name for
  // the same fact is a second thing to keep in step.
  //
  // The checked border is a VARIANT SELECTOR, so it carries an attribute's
  // specificity and beats the plain `border-border` beside it whatever order
  // the generator picks. That is why this one needs no `false` branch, where
  // the toggle and the release row did.
  // `bg-transparent` IS NOT DECORATION: dropped, the browser paints its own
  // button grey — rgb(239,239,239) under near-white text, and the
  // accessibility audit read ten contrast failures. The oracle could not:
  // these buttons sit in none of its 33 measured regions.
  "opt group flex items-center gap-5 w-full min-h-[48px] py-4 px-6 border border-border " +
    "rounded-3 bg-transparent text-left aria-checked:border-primary " +
    "aria-checked:[background:color-mix(in_oklab,var(--color-primary)_8%,transparent)]",
);

/**
 * The option's mark.
 *
 * A checked radio is a solid dot; a checked box is a tick. Two distinct shapes,
 * including once checked — which is the whole point of the rule above.
 */
export const optionMark = cva(
  "mark relative flex-none w-[20px] h-[20px] border-2 " +
    "transition-[border-color,background-color] duration-150 ease-standard " +
    "group-aria-checked:border-primary group-aria-checked:bg-primary",
  {
    variants: {
      kind: {
        radio:
          "rounded-full group-aria-checked:after:content-[''] group-aria-checked:after:absolute group-aria-checked:after:inset-[4px] group-aria-checked:after:rounded-full group-aria-checked:after:bg-primary-foreground",
        check:
          "rounded-2 group-aria-checked:after:content-[''] group-aria-checked:after:absolute group-aria-checked:after:left-[5px] group-aria-checked:after:top-[1px] group-aria-checked:after:w-[5px] group-aria-checked:after:h-[10px] group-aria-checked:after:border-solid group-aria-checked:after:border-primary-foreground group-aria-checked:after:[border-width:0_2px_2px_0] group-aria-checked:after:[transform:rotate(45deg)]",
      },
    },
    // A DEFAULT, BECAUSE `VariantProps` MAKES THE PROP OPTIONAL. Without one,
    // `optionMark()` type-checks and emits no shape — a square mark with no
    // radius and no tick, which is neither control. A radio is the shape the
    // group defaults to elsewhere.
    defaultVariants: { kind: "radio" },
  },
);

/**
 * The option's label.
 *
 * A HINT THAT WRAPS makes its row taller than its neighbours and the group
 * loses its single size: one line, unless the caller's hint is a sentence.
 */
export const optionLabel = cva(
  "lb flex-1 min-w-0 text-4 font-medium " +
    "[&_small]:block [&_small]:text-2 [&_small]:font-normal [&_small]:text-muted-foreground [&_small]:mt-1",
  {
    variants: {
      // WHAT THE CHOICE MEANS IS READ WHOLE where it is a sentence: cut, « Piste française (VF, MULTI, VF… » left
      // out half of what the choice accepts. A name on one line keeps its ellipsis.
      wraps: {
        true: "[&_small]:whitespace-normal [&_small]:[overflow-wrap:anywhere]",
        false: "[&_small]:overflow-hidden [&_small]:text-ellipsis [&_small]:whitespace-nowrap",
      },
    },
    defaultVariants: { wraps: false },
  },
);

/** What kind of choice a group is; also a line that names a release, a token with no space, so it wraps inside it. */
export const optionKind = cva("optkind text-2 text-muted-foreground mt-0 mx-0 mb-3 [overflow-wrap:anywhere]");

/** A hint under a quality setting. */
export const qualityHint = cva("qhint text-2 text-muted-foreground leading-[1.45]");

/** The search field's frame. */
export const searchField = cva("search flex items-center gap-4 bg-muted rounded-3 py-0 px-5");

// `searchIcon` STOOD HERE AND COULD NEVER BE APPLIED. `<Icon>` renders an
// `<svg>` and takes no class of its own, so the surface that HOSTS an icon is
// the only thing that can size it — which is why `styles/base.css` sizes
// `.search svg` with a descendant selector and argues the case in its own
// comment. A variant nothing can call is not a contract waiting for a call
// site; it is a declaration that reads as covered and covers nothing. Removed
// at L10-bis with the arm that found it (B-139): the rule it duplicated is
// live in `base.css` and survives L13, since only `legacy.css` dies there.

/**
 * The search input.
 *
 * `text-6` IS 16px AND THAT IS NOT A STYLE CHOICE: below it, iOS Safari zooms
 * a focused field, and the viewport meta no longer forbids the zoom because
 * forbidding it failed WCAG 1.4.4 (D-L06-6).
 */
export const searchInput = cva(
  // THE FONT IS INHERITED PROPERTY BY PROPERTY, and neither shorthand works
  // here. `font-[inherit]` sets the FAMILY alone and left line-height at the
  // browser's input default — 0.6px. `[font:inherit]` is the real shorthand
  // and resets the SIZE too, and utilities carry no order I control, so it
  // raced `text-6` and won — 2.7px, the wrong way. Named one at a time, the
  // declarations touch different properties and cannot race at all.
  "flex-auto min-w-0 [border:0] bg-transparent text-foreground " +
    "[font-family:inherit] [font-weight:inherit] [font-style:inherit] " +
    "[line-height:inherit] text-6 " +
    "py-4 px-0 outline-none placeholder:text-muted-foreground",
);

/**
 * The clear button.
 *
 * Transplanted from the app's own stylesheet, where the class was used in
 * markup without ever having been ported — so the button had no size of its
 * own: 26px, below the touch target. It is 32px here, and the gap with the app
 * is a declared exception.
 */
export const searchClear = cva(
  "searchclear flex-none grid place-items-center w-[32px] h-[32px] -mr-4 " +
    "[border:0] rounded-full bg-transparent text-muted-foreground",
);

/**
 * A button that is an ICON, at the one size the system offers.
 *
 * THE SAME CLOSED SET AS `actionButton`, for the same ruling: the interface's
 * buttons are components that do not accept every size. One branch today,
 * `standard`: a 32 px box carrying a 16 px drawing, `searchClear`'s figure —
 * the nearest icon control a finger already uses. A size outside the set is a
 * compile error at the call site.
 *
 * THE DRAWING'S SIZE IS PART OF THE SIZE, as in `actionButton`'s `footer`: an
 * `<svg>` given no size takes the replaced-element default and is stretched by
 * the box, which is how a button came out 245 px tall.
 *
 * Its first wearer is a MARK rather than a control — the check at a resolution
 * candidate's right edge, inside the card that is the button — so it sets no
 * colour: the tone is its wearer's.
 */
export const iconButton = cva(
  "inline-grid flex-none place-items-center rounded-full [border:0] bg-transparent p-0",
  {
    variants: {
      size: {
        standard:
          "w-[32px] h-[32px] [&>svg]:w-[16px] [&>svg]:h-[16px] [&>svg]:flex-none",
      },
    },
    defaultVariants: { size: "standard" },
  },
);

/** The filter zone under the tabs: the search field, the pills, the switch. */
export const filterZone = cva("filters pt-0 px-7 pb-4 border-b border-border bg-background desk:mx-7 desk:px-0");

/** The row holding the filter pills and the view switch. */
export const pillBar = cva("pillbar flex items-center gap-0 mt-4");

/**
 * The pills' strip.
 *
 * `touch-pan-x touch-pan-y` is COMPOSITOR-FACING and held by
 * `scripts/check-compositor-css.py`: it reserves both axes for scrolling so
 * the strip cannot be mistaken for a swipe gesture. Its bar is hidden (D11's one
 * exception: the chips are the affordance), with `!` because the unlayered
 * `* { scrollbar-width: thin }` beats any layered utility (B-336).
 */
export const pillScroll = cva("flex-auto min-w-0 flex gap-3 pr-4", {
  variants: {
    // THE ONE PILL'S STRIP WRAPS, IT NO LONGER SCROLLS (maquette-blocked § 1.9):
    // every train of pills became the one-pill selector, whose reason is that
    // pills scrolling sideways hide what is off-screen — so at 320 px the sort
    // pill goes under the filter pill, whole, rather than off the edge. The
    // pull-to-refresh still leaves the strip alone (`.pillscroll`). HELD, the
    // place carries one thing that is not a pill — Découvrir's header, which
    // wraps of its own — so it refuses no pull: a page whose top row is its
    // header must still pull (CI's harness on #657, `touch.py` on
    // `discover-full`).
    train: {
      true:
        "pillscroll flex-wrap overflow-x-auto [scrollbar-width:none]! [&::-webkit-scrollbar]:hidden " +
        "touch-pan-x touch-pan-y",
      false: "",
    },
  },
  defaultVariants: { train: true },
});

/**
 * One filter pill.
 *
 * `group` is here so the COUNT inside can answer the pill's pressed state:
 * `aria-pressed` is already on the button for assistive technology, and the
 * count reads it rather than carrying a second name for the same fact.
 */
export const filterPill = cva(
  "pill group flex-none text-3 font-semibold py-2 px-5 rounded-full border border-border " +
    "bg-transparent text-muted-foreground whitespace-nowrap " +
    "aria-pressed:bg-primary aria-pressed:border-primary aria-pressed:text-primary-foreground",
);

/**
 * The count a pill carries.
 *
 * SECONDARY IS A TONE, NOT AN OPACITY. Written as `opacity` it blended into
 * whatever sat behind it, so the tone reaching the eye was one the palette
 * never declared — the muted label lost a third of its separation and landed
 * under AA (D-L06-5).
 */
export const filterPillCount = cva(
  "c ml-2 font-medium text-pill-count-foreground " +
    "group-aria-pressed:text-pill-count-foreground-selected",
);

/** The view switch's wrapper, with its own divider drawn by a pseudo-element. */
export const viewSwitchWrap = cva(
  "vswwrap flex-none flex items-center gap-4 pl-4 bg-background " +
    "before:content-[''] before:w-[1px] before:h-[22px] before:bg-border",
);

/** The view switch itself. */
export const viewSwitch = cva("vsw flex gap-1 p-1 bg-muted rounded-3");

/** One button of the view switch. */
export const viewSwitchButton = cva(
  // THE ACTIVE OPTION IS THE SEGMENT THE TABS DRAW (`segmentTab`): the track's
  // lighter plate, the foreground tone and the plate's shadow — for BOTH sizes.
  // Only the `text` size carried it, so an icon switch (Suivis, Médiathèque,
  // Découvrir) showed three alike icons whatever view was in force (B-692).
  "[border:0] rounded-2 bg-transparent text-muted-foreground aria-pressed:bg-background " +
    "aria-pressed:text-foreground aria-pressed:[box-shadow:var(--mq-shadow-vsw)]",
  {
  variants: {
    // An ICON picks a view (a list, a grid); TEXT picks a value in place (a
    // kind, a provider, an appearance) — one segmented control, two sizes.
    size: {
      icon: "w-[32px] h-[28px] grid place-items-center",
      text: "text-3 font-semibold py-3 px-6",
    },
  },
  defaultVariants: { size: "icon" },
  },
);

/** The « N titles » line under the filters; its actions sit together, at its own gap. */
export const countLine = cva(
  "countline flex items-center gap-3 pt-4 px-7 pb-0 text-2 text-muted-foreground [&>button+button]:ml-0",
);

/** The action at the end of the count line. */
export const countLineAction = cva(
  "ml-auto [border:0] bg-transparent text-primary-text text-2 font-semibold " +
    "flex items-center gap-2 p-0",
);

// A CREATION'S OWN PAGE AND ITS VALIDATED FORM (the operator, 2026-10-04: « dès
// qu'on a des créations dans ce genre il faut préférer une page et un formulaire
// avec validation plutôt que tout mettre en vrac sur une page »). `ui/creation-form.tsx`
// draws it.

/** A creation form: its fields stacked, its act last. */
export const creationForm = cva("creation-form flex flex-col gap-6");

/** One field: its label over its control, what is wrong said under it. */
export const formField = cva("form-field flex flex-col gap-2 text-3 text-muted-foreground");

/**
 * A field's control — a bordered box at the type scale's 16px, so a focused
 * field never zooms iOS; its border says when what it holds is refused.
 */
export const formControl = cva(
  "form-control w-full min-w-0 rounded-3 border bg-background text-foreground text-6 py-4 px-5 "
    + "[font-family:inherit] outline-none focus-visible:outline-2 focus-visible:outline-primary",
  {
    variants: { invalid: { true: "border-danger", false: "border-border" } },
    defaultVariants: { invalid: false },
  },
);

/** The mark a REQUIRED field's label carries, beside its words. */
export const requiredMark = cva("required-mark text-danger-text font-semibold");

/** What is wrong with one field, said under it. */
export const fieldError = cva("field-error text-3 text-danger-text");

/** A field's guidance, under it, when it has some. */
export const fieldHint = cva("field-hint text-2 text-muted-foreground leading-[1.45]");
