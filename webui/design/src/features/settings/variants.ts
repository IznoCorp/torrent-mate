// CONFIGURATION — the rows, the panel's fields and the save bar, as typed
// variants.
//
// A SETTING ROW IS A LIST ROW, NOT A FORM FIELD: the control lives in the
// panel that opens over it (R56), deliberately, because a screen of live
// inputs on a phone is a screen where every scroll risks changing something.
import { cva } from "../../ui/cva";


/**
 * One setting, as a row.
 *
 * `modified` marks a setting the operator has TOUCHED but not yet written. It
 * is marked on the ROW, where it is read, and not only in a counter at the
 * bottom — hence the bar drawn as a `::before` rather than a colour change
 * nobody would notice mid-list.
 */
export const settingsRow = cva(
  // `border-0 border-b`, NOT `[border:0] border-b`. The arbitrary SHORTHAND
  // is placed among the arbitrary properties and reset the bottom edge the
  // `border-b` beside it had just set — the row lost its separator. The two
  // width utilities are sorted by the generator, all-sides before one-side,
  // which is the order the prototype wrote by hand.
  "settingrow flex items-center gap-5 w-full text-left border-0 " +
    "border-b border-border bg-transparent hover:bg-muted py-5 px-1 text-foreground last:border-b-0 " +
    "[&_.rl]:block [&_.rl]:min-w-0 [&_.rl]:flex-1 [&_.rl]:text-4 " +
    "[&_.rf]:block [&_.rf]:mt-1 [&_.rf]:text-2 [&_.rf]:text-muted-foreground [&_.rf]:font-mono " +
    // A KEY HAS NO SPACE TO WRAP AT: left whole, a long one runs under the value beside it.
    "[&_.rf]:[overflow-wrap:anywhere] " +
    // THE VALUE WRAPS, NEVER ELLIPSISES: a schedule said in words (« toutes les heures, à la 15ᵉ
    // minute ») is longer than 45 % of a phone row, and « toutes les heures, à la 15… » hid the very
    // minute that tells two schedules apart — « Rien d'essentiel n'est tronqué » (§ 12), as the
    // label beside it wraps. `anywhere` also breaks a path or a key no space would cut.
    "[&_.rv]:flex-none [&_.rv]:max-w-[45%] [&_.rv]:text-right [&_.rv]:[overflow-wrap:anywhere] " +
    // A DESKTOP ROW HAS ROOM the phone's has not: a long value takes it before it wraps.
    "desk:[&_.rv]:max-w-[60%] " +
    "[&_.rv]:text-3 [&_.rv]:font-semibold [&_.rv]:[font-variant-numeric:tabular-nums]",
  {
    variants: {
      modified: {
        true:
          "modified [&_.rv]:text-primary-text before:content-[''] before:w-[3px] " +
          "before:self-stretch before:rounded-full before:bg-primary before:-mr-2",
        false: "",
      },
    },
    defaultVariants: { modified: false },
  },
);

/**
 * A field inside the panel. `list` stacks its rows instead of laying them out.
 *
 * It keeps the panel's block gap above and under itself: the chip above it and the actions under it
 * bring none, or less.
 */
export const panelField = cva("field flex my-7", {
  variants: {
    // `items-*` and `gap-*` live in BOTH branches, never in the base: a
    // property a variant may change cannot sit where it would race it.
    list: {
      true: "list flex-col items-stretch gap-3",
      false: "items-center gap-5",
    },
    // A field that refuses an edit says so in a note, and the note sits flush:
    // the field already spaces itself, so the note's own bottom margin is taken
    // away here, where the field knows it holds one.
    readOnly: {
      true: "readonly [&_.rulenote]:m-0",
      false: "",
    },
    // A field whose guidance is a sentence lets it take the line under the input.
    wraps: {
      true: "flex-wrap",
      false: "",
    },
  },
  defaultVariants: { list: false, readOnly: false, wraps: false },
});

/**
 * The field's input.
 *
 * 16px, and that is not a style choice: below it iOS Safari zooms a focused
 * field, and the viewport meta no longer forbids the zoom because forbidding it
 * failed WCAG 1.4.4 (D-L06-6). The font is inherited property by property —
 * the `font` shorthand would race the size (phase 9's lesson).
 */
export const fieldInput = cva(
  "fieldinput flex-1 min-w-0 py-5 px-6 rounded-3 border border-border bg-background " +
    "text-foreground [font-weight:inherit] [font-style:inherit] " +
    "[line-height:inherit] text-6 " +
    "focus-visible:outline-2 focus-visible:outline-primary focus-visible:outline-offset-1",
  {
    variants: {
      mono: { true: "mono font-mono", false: "[font-family:inherit]" },
    },
    defaultVariants: { mono: false },
  },
);

/**
 * A ranking criterion's weight, typed in its row. The settings' own field, sized
 * to a number: 16px for the same reason, narrow because a weight is short. No
 * native spinner: it keeps room at the right even undrawn, and the digits would
 * stand off the edge they are aligned on. The arrow keys still step the value.
 */
export const weightInput = cva(
  "fieldinput flex-none w-[72px] min-h-[44px] py-4 px-5 rounded-3 border border-border bg-background " +
    "text-foreground text-right [font-family:inherit] [font-weight:inherit] text-6 " +
    "focus-visible:outline-2 focus-visible:outline-primary focus-visible:outline-offset-1 " +
    "[appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none",
);

/**
 * The unit a numeric field carries, beside its input and never shrinking.
 *
 * `sentence` is the written form a duration asks (« un nombre et son unité : s, m, h, d … »): it is no unit, and
 * held on one line beside the input it ran out of the panel at a phone's width. It takes its own line, and wraps.
 */
export const fieldUnit = cva("fieldunit text-3 text-muted-foreground", {
  variants: {
    sentence: {
      true: "basis-full min-w-0",
      false: "flex-none",
    },
  },
  defaultVariants: { sentence: false },
});

/** One of a schedule's controls: its name over it, each a finger high. */
export const scheduleControl = cva(
  "flex flex-col gap-2 text-3 text-muted-foreground [&>select]:min-h-[44px] [&>input]:min-h-[44px]",
);

/** What the schedule in the field means, in words: the sentence that says what « Valider » will take. */
export const scheduleMeaning = cva("m-0 text-4 font-semibold text-foreground");

/** The label of a field that has no input of its own. */
export const fieldLabel = cva("fieldlabel text-4 text-muted-foreground");

/** One entry of a list field. */
export const listItem = cva(
  // THE CONTROLS BESIDE IT ARE A FINGER WIDE, so the value WRAPS in what they leave: cut, a folder's path or a
  // release word showed its first letters alone (§ 12).
  "litem flex items-center pl-6 pr-2 rounded-3 border border-border bg-background text-4 " +
    "[&_span]:flex-1 [&_span]:min-w-0 [&_span]:py-4 [&_span]:[overflow-wrap:anywhere]",
);

/**
 * The control that removes one: 44 px for the finger.
 *
 * IT SIZES ITS OWN ICON, as `listMove` does. The size was a rule of the base layer naming one class, and the arrows,
 * built beside it without a rule of their own, came out 4 px wide: an `<svg>` with no size takes what the flex box
 * leaves it (rehearsal, 2026-12-27: « Monter » and « Descendre » were there and invisible).
 */
export const listRemove = cva(
  "lremove flex-none grid place-items-center w-[44px] h-[44px] [border:0] bg-transparent text-muted-foreground " +
    "[&>svg]:w-[16px] [&>svg]:h-[16px]",
);

/** The control that moves one a place up or down, 44 px for the finger; dimmed at the end it cannot pass. */
export const listMove = cva(
  "lmove flex-none grid place-items-center w-[44px] h-[44px] [border:0] bg-transparent text-foreground " +
    "disabled:opacity-30 [&>svg]:w-[18px] [&>svg]:h-[18px]",
);

/** One entry of a structure, read-only: its keys and values. */
export const structureEntry = cva(
  "sentry flex flex-col gap-2 m-0 py-4 px-6 rounded-3 border border-border bg-background text-3",
);

/** One key and its value, in a structure's entry. */
export const structureLine = cva(
  "sline flex gap-4 [&_dt]:flex-none [&_dt]:text-muted-foreground " +
    "[&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:flex-1 [&_dd]:text-right [&_dd]:[overflow-wrap:anywhere]",
);

/** The control that adds one. */
export const listAdd = cva(
  "ladd flex items-center justify-center gap-3 p-5 rounded-3 border border-dashed border-border " +
    "bg-transparent text-muted-foreground text-3 font-semibold",
);

/**
 * The save bar.
 *
 * It exists only when there is something to save, and it says WHAT it will
 * write — a save that names no file asks for trust nobody owes it. It sits
 * above the tab bar, like every other fixed thing.
 */
export const saveBar = cva(
  "savebar absolute left-0 right-0 bottom-[var(--tm-bottom-bar-h,0px)] z-40 flex flex-wrap items-center " +
    "gap-5 py-5 px-7 border-t border-border bg-background " +
    "[&_.sn]:flex-1 [&_.sn]:min-w-0 [&_.sn]:text-3 [&_.sn]:leading-[1.35] [&_.sn]:text-muted-foreground " +
    "[&_.sn_b]:block [&_.sn_b]:text-foreground [&_.sn_b]:text-4 " +
    // THE BUTTON KEEPS ITS WORD'S WIDTH: a submit is `w-full` and `flex-none`,
    // which in this row took the whole width and crushed the sentence beside it
    // to a word per line at 320 px.
    "[&>button]:w-auto " +
    // SPANNING THE COLUMN ONLY on a desktop, as the selection bar does (DECIDED 1 = C, 7 = B): what
    // it will write and « Enregistrer » within one glance, beside the pinned menu, never across the window.
    "desk:left-[var(--tm-rail-w)] desk:mx-auto desk:max-w-[var(--tm-column-w)] desk:border-x desk:rounded-t-4 " +
    // UNDER THE RUBRIC where an index stands beside it: never across the index and half the rubric.
    "desk:[.device:has([data-split=beside])_&]:left-[calc(var(--tm-rail-w)+var(--spacing-7)+var(--tm-split-list-w)+var(--tm-split-gap))] " +
    "desk:[.device:has([data-split=beside])_&]:right-[var(--spacing-7)] desk:[.device:has([data-split=beside])_&]:mx-0",
);

/** A notice the save bar carries: a line of its own, over the sentence and « Enregistrer ». */
export const saveBarNotice = cva("basis-full min-w-0");

/**
 * A ranking criterion's row on a desktop: the weight BESIDE its criterion, at the row's end, as a
 * switch sits beside its row (DECIDED 1 = C). On a phone the field keeps its line under the criterion,
 * in line with its text and off the row's lower edge.
 */
export const rankingCriterion = cva(
  "[&>label]:ml-5 [&>label]:mb-4 desk:[&>label]:ml-0 desk:[&>label]:mb-0 " +
    "desk:flex desk:items-center desk:gap-x-4 desk:pr-5 desk:[&>.fw]:flex-1 desk:[&>.fw]:min-w-0 " +
    // The refusal of what is typed keeps a line of its own, under the criterion.
    "desk:flex-wrap [&>p]:basis-full [&>p]:mx-5 [&>p]:mt-0 [&>p]:mb-4",
);

/** A criterion's weight: its label, then its box, on one line. */
export const weightField = cva("inline-flex items-center gap-4 text-3 text-muted-foreground");

/** « Relire le classement »: the conflict's way out, at a finger's height. */
export const readAgainAction = cva("min-h-[44px]");

/**
 * The line under a setting that cannot run: a provider enabled whose key is absent.
 *
 * Warning-toned and plain text, never mono: it is a sentence about the setting, not its key.
 */
export const cannotRunNote = cva(
  "block mt-1 text-2 font-normal text-warning-text [overflow-wrap:anywhere]",
);

/**
 * The line under a provider's switch when its source refuses our key (row 916).
 *
 * Danger-toned, as the refusal reads on Système and on the secret's chip: the key is refused, which is a fault and
 * not a setting that merely cannot run yet. Same box as `cannotRunNote`.
 */
export const keyRefusedNote = cva(
  "block mt-1 text-2 font-normal text-danger-text [overflow-wrap:anywhere]",
);

/**
 * A release name in the ranking preview.
 *
 * A name is a dotted string with no space, wider than a phone's cell: it breaks anywhere instead of running
 * out of the cell and under the score beside it.
 */
export const previewName = cva("[overflow-wrap:anywhere]");
