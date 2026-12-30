// A swipe row put back at rest once one of its acts is tapped: read by every verb a row carries.
import { collapseOpenRow, openRow } from "../../lib/swipe-arbitration";

/**
 * Puts a swipe row back at rest after one of its actions is tapped.
 *
 * Exactly what the delegation did: the open card collapses, any other card
 * loses its drag offset. A tap from the panel has no row, and nothing moves.
 *
 * IT ASKS THE GESTURE DIRECTLY NOW. The row's state was the engine's and this
 * module reached it through `window.openCard` / `window.collapseCard` — two
 * reaches the gesture's move takes away (ruling 79-bis's owed): the arbitration
 * is `lib/`'s, and a feature may read `lib/`.
 *
 * @param element The action tapped.
 */
export function settleSwipeRow(element: HTMLElement): void {
  const card = element
    .closest('[data-part="swipe"]')
    ?.querySelector<HTMLElement>('[data-part="card"]');
  if (!card) return;
  if (openRow() === card) collapseOpenRow();
  else card.style.transform = "";
}
