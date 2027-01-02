// « Comptes »' own drawing: the small forms its panels and Profil carry (a role's
// name, a provisional password, one's own password) and their fields, and an
// account's row once an Admin cut its access. A CREATION is not one of them: it
// opens its own page, drawn by `ui/creation-form.tsx`.
//
// The fields take the settings editor's shape — a bordered box at the type
// scale's 16px, so a focused field never zooms iOS — without importing that
// feature (invariant 7).
import { cva } from "../../ui/cva";

/** A small form: its labels stacked, one field under each. */
export const accountForm = cva("flex flex-col gap-5 mt-6 [&_label]:flex [&_label]:flex-col [&_label]:gap-2 [&_label]:text-3 [&_label]:text-muted-foreground");

/**
 * The place kept under a form's button for what became of it: four lines of the panel's text, which hold the
 * longest sentence at a phone's width, so nothing above it moves when the sentence changes.
 */
export const accountSaid = cva("account-said min-h-[92px]");

/** One field of the form. */
export const accountField = cva(
  "w-full min-w-0 rounded-3 border border-border bg-background text-foreground text-6 py-4 px-5 "
    + "[font-family:inherit] outline-none",
);

/**
 * An account row's body, by its access: a CUT account reads as set aside — its
 * words muted — beside the chip that names the cut (the operator, 2026-10-04).
 *
 * `account-body` is its identity and carries no style: a factory's anchor is the
 * first token of its base, and a base left empty is a factory no reader can pair.
 */
export const accountBody = cva("account-body", {
  variants: { cut: { true: "[&_.fn]:text-muted-foreground [&_.fr]:opacity-70", false: "" } },
  defaultVariants: { cut: false },
});

/** The line that says an account's access: as tall for its words as for the chip of a cut one, so no row moves. */
export const accessLine = cva("access-line flex items-center min-h-[26px]");

/** A key or an address to copy: whole, on as many lines as it takes, selectable. */
export const accessSecret = cva(
  "access-secret block w-full min-w-0 break-all select-all rounded-3 border border-border bg-background "
    + "py-4 px-5 text-3 text-foreground",
);

/**
 * A row of the account page whose control is a button: a session's « Mettre fin », « Installer
 * l'app », « Activer sur cet appareil ». `actionButton` is full width, so the ROW gives its button
 * a width of its own at the right edge, as a switch has: its words', never under 120px — which
 * holds every label of a session's button in both languages, so no row's differs and none moves
 * while an end is asked — and never over 35% of the row, a longer label taking two even lines.
 * On a phone that share is under the 120px, so every button is 120px there. The text keeps the
 * rest.
 *
 * `action-row` is its identity and carries no style: a factory's anchor is the first token of its
 * base.
 */
export const actionRow = cva(
  "action-row [&>button]:w-auto [&>button]:min-w-[120px] [&>button]:max-w-[35%] [&>button]:shrink-0 "
    + "[&>button]:text-balance",
);

/**
 * One session of « Appareils connectés », by where it stands. THE STATES: the current session is the device in hand and is never revocable; another one is at
 * rest, being ended (muted while the server is asked), held (ended once the network is back),
 * or refused (said under it, the session still live).
 *
 * `session-row` is its identity. Its lines are balanced: a last-seen date wrapping on a phone
 * splits into two even lines rather than leaving its minutes alone on the second.
 */
export const sessionRow = cva("session-row [&>div:first-child>div]:text-balance", {
  variants: {
    state: {
      current: "",
      rest: "",
      ending: "opacity-60",
      held: "opacity-70",
      refused: "",
    },
  },
  defaultVariants: { state: "rest" },
});

/**
 * One notice, by whether the account has read it: an unread one leads with a bar in the accent
 * and a heavier line, a read one is muted.
 *
 * `notice-row` is its identity. Its « New » chip keeps its own size and sits at the row's top: a
 * long notice (a system one runs three lines on a phone) must neither stretch it into a tall pill
 * nor squeeze it off the card's edge.
 */
export const noticeRow = cva(
  "notice-row items-start [&>[data-part='chip']]:shrink-0 [&>[data-part='chip']]:self-start",
  {
    variants: {
      unread: {
        true: "[border-inline-start:3px_solid_var(--color-primary)] pl-4 font-semibold",
        false: "text-muted-foreground [border-inline-start:3px_solid_transparent] pl-4",
      },
    },
    defaultVariants: { unread: false },
  },
);

/**
 * The block of notices, by where it stands. THE STATES: being
 * read, unread-and-failed (said with a retry), none to report, the list, the mark being written,
 * the mark refused (said, the notices still unread) or held (said; the network is down and the
 * mark leaves with the outbox, so it is not offered twice).
 *
 * `notices-block` is its identity and carries no style of its own: the block is drawn as a `section()`
 * (the heading and its content apart), at the call site.
 */
export const noticesSection = cva("notices-block", {
  variants: {
    state: {
      loading: "",
      failed: "",
      empty: "",
      list: "",
      marking: "",
      "mark-failed": "",
      held: "",
    },
  },
  defaultVariants: { state: "list" },
});

/**
 * The « Appareils connectés » block: the sessions section and the sign-in notices under it are two
 * sections of the page, so they are apart by the page's own gap between sections (`body`'s `gap-7`),
 * and each draws its own heading, guidance and panel apart by `section()`'s.
 */
export const sessionsSection = cva("flex flex-col gap-7");

/**
 * The numbered steps of the install by hand, over `guidance()`: a list draws its numbers OUTSIDE its
 * items, in the left padding, and a paragraph's padding is narrower than a number.
 */
export const installSteps = cva("install-steps pl-9");
