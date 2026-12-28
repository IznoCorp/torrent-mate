// WHAT A DIALOG IS, AS FACTS. `ui/panel/contract.ts` is the precedent and the
// posture is the same: a producer describes what it wants said and offered, and
// the markup is the component's. The two producers this replaces handed
// `openDlg` an HTML STRING — several hundred characters of template, with the
// escaping done by hand at every interpolation.

/** One run of a paragraph. `strong` is the `<b>` the copy leans on. */
export type DialogRun = { text: string; strong?: boolean };

/** One line of a manifest: what it names, and its figure. */
export type DialogEntry = { text: string; value: string };

/** The lines a long manifest keeps folded: the words that offer them, the words that fold them back. */
export type DialogFold = { open: string; close: string; entries: DialogEntry[] };

export type DialogBlock =
  | { type: "paragraph"; runs: DialogRun[] }
  /* EXACTLY WHAT WOULD BE TOUCHED, line by line, with its figure. */
  | { type: "manifest"; entries: DialogEntry[]; folded?: DialogFold }
  /* NAMED VALUES ONE UNDER THE OTHER, for values too long to sit beside their name. */
  | { type: "facts"; label: string; entries: { label: string; value: string }[] }
  /* A TEXT SHOWN AS IT IS WRITTEN, its line breaks kept: what would be sent, word for word.
     `columns` for one aligned by spaces, drawn in the fixed-width face. */
  | { type: "excerpt"; label: string; text: string; columns?: boolean }
  | { type: "warning"; strong: string; text: string }
  /* ONE CHOICE THE CONFIRMATION CARRIES, with its default: a box the operator
     may uncheck before confirming. The producer keeps the value — `toggle` tells
     it — so the act it confirms reads what the box says. */
  | { type: "check"; label: string; checked: boolean; toggle: (checked: boolean) => void }
  /* ONE OF SEVERAL ACTS: what the one chosen touches is drawn under the options. The producer keeps which —
     `choose` tells it. The first is chosen from the start, unless the choice is `open`: nobody can say which one
     was meant, and an action that is `afterChoice` waits for it. */
  | { type: "choice"; label: string; open?: boolean; options: { label: string; body: DialogBlock[] }[]; choose: (index: number) => void };

export type DialogAction = {
  text: string;
  tone?: "danger" | "dangerOutline" | "primary" | "ghost";
  /** The `data-*` the document-level delegation reads. It moves at L19. */
  target?: Record<string, string>;
  /**
   * What the act IS, where the producer keeps it as a closure. One that hands its promise back is said under way
   * until it lands: the dialog closes at the tap, and its button with it.
   */
  run?: () => unknown;
  /** Cannot be taken while an `open` choice of the body is not made. */
  afterChoice?: boolean;
  /** Closes and does nothing else. */
  dismiss?: boolean;
};

export type DialogDescriptor = {
  /** The dialog's NAME. It reads its own heading; there is no second copy. */
  heading: string;
  body: DialogBlock[];
  actions: DialogAction[];
  /**
   * `full` for a confirmation that shows a content to read: the whole screen on
   * a phone, large on a desktop (nearly the whole height, most of the width),
   * its body scrolling between the heading and the buttons.
   */
  size?: "full";
  /** What stays beside the buttons, never scrolled away: why there is no act, say. */
  footer?: DialogBlock[];
};

/**
 * Refuses a block nobody declared.
 *
 * A dispatcher that draws nothing for an unknown kind is a dispatcher that
 * ships a blank dialog, and a blank confirmation is worse than none. It raises
 * instead, and the refusal is provable from OUTSIDE — `window.__unknownDialog`
 * calls this as a plain function, exactly as `window.__unknownPanel` does for
 * the panel.
 *
 * Args:
 *     block: Whatever arrived.
 *
 * Raises:
 *     Error: Always.
 */
export function refuseDialogBlock(block: { type: string }): never {
  throw new Error(`dialog: no block draws « ${block.type} »`);
}
