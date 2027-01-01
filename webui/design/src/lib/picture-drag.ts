// A picture is never picked up by a mouse that drags.
//
// FIREFOX ALONE NEEDS IT: a swiped row tells its pictures `-webkit-user-drag: none`, which Chromium and WebKit follow and
// Firefox does not know. It picked the poster up, cancelled the pointer, and the card under it could not be swiped away.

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
