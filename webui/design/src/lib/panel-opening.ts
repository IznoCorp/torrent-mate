// Which opening of the bottom panel is on screen, and what leaves with it.
//
// THE PANEL IS ONE PERSISTENT NODE whose content is redrawn from one subject to the next, and kept drawn after a
// close while the sheet slides out. React therefore reused a field from one panel to the next: the text typed under
// one secret stood in the next secret's field, and one tap wrote it into another key (played on dev, 2026-12-26).
// Each OPENING has a number, which keys the content (`ui/sheet.tsx`): a panel drawn again keeps its fields, a panel
// opened — another one, or the same one after a close — is drawn with fresh ones.
//
// AND AN ANSWER THAT ENDS A PANEL ENDS ITS OWN. A write answered after its panel was left closed whichever panel had
// been opened since, with what was typed in it: the act takes the panel at its tap (`currentPanel`), and closes only
// that one (`closePanelOf`).
import { panel } from "./shell-doors";

/** How many openings there were: the number of the one drawn. */
let openings = 0;
/** How many times a panel was left, by a close or by another taking its place. */
let departures = 0;
/** What acts on a panel being left, in the order it was declared. */
const leavers: (() => void)[] = [];

/**
 * The number of the opening drawn: the key of the panel's content.
 *
 * @returns The number.
 */
export function panelOpening(): number {
  return openings;
}

/** Counts a new opening, before its content is drawn. */
export function panelOpened(): void {
  openings += 1;
}

/**
 * Declares what happens to a feature's own state when a panel is left.
 *
 * @param leave What to do.
 */
export function onPanelLeft(leave: () => void): void {
  leavers.push(leave);
}

/**
 * Says the panel on screen is left: closed by any way, or replaced by another.
 *
 * EVERY SECRET TYPED IN IT IS EMPTIED AT ONCE: the content stays drawn while the sheet leaves, and a password or a
 * key must not stay in the page behind it.
 */
export function panelLeft(): void {
  departures += 1;
  globalThis.document
    ?.querySelectorAll<HTMLInputElement>('#sheetin input[type="password"]')
    .forEach((field) => {
      field.value = "";
    });
  for (const leave of leavers) leave();
}

/**
 * The panel an act is tapped in, to give to `closePanelOf` once the act is answered.
 *
 * @returns Its token.
 */
export function currentPanel(): number {
  return departures;
}

/**
 * Closes the panel an act was tapped in, unless it was left since: another one keeps what is typed in it.
 *
 * @param tappedIn What `currentPanel` answered at the tap.
 */
export function closePanelOf(tappedIn: number): void {
  if (tappedIn === departures) panel?.close();
}
