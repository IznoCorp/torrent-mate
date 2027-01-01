// A picture is never picked up by a mouse that drags.
//
// ONE ENGINE ONLY: a poster is the picture of a link that says it is not draggable, and Chromium and WebKit take that
// for the picture too. Firefox does not: it picked the picture up, cancelled the pointer, and the card or the row under
// it could not be swiped away at all.

/**
 * Leaves every picture where it is while a mouse drags over it.
 *
 * @param frame The element the surfaces are drawn inside.
 */
export function keepPicturesInPlace(frame: HTMLElement): void {
  frame.addEventListener("dragstart", (event) => {
    if ((event.target as Element).closest?.("img")) event.preventDefault();
  });
}
