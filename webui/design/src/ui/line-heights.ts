// THE HEIGHTS A WINDOWED LIST HAS MEASURED, kept while the document lives.
//
// Lines are not one height: a title is never cut. A list come back to — Retour from a
// sheet — is drawn anew, with one pitch for every line it has not measured yet, while the
// port gets the offset it had: over a few hundred lines the two disagree by a screen, and
// the reader finds other rows. With the heights it had, the same offset is the same row.
//
// ONE LIST AT A TIME, the last one drawn: another question, another drawing or another
// width is another list, and starts with none.

let heldFor: string | null = null;
let heights = new Map<number, number>();

/**
 * The heights known for a list, by line. The caller writes what it measures into them.
 *
 * @param list What makes it this list: its question, its drawing, its width.
 * @returns The heights, empty for a list that is not the last one drawn.
 */
export function lineHeightsOf(list: string): Map<number, number> {
  if (heldFor !== list) {
    heldFor = list;
    heights = new Map();
  }
  return heights;
}
