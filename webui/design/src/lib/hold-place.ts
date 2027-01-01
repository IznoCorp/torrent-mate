// What is about to be pressed stays where it is while the page changes above it.
//
// A BROWSER ANCHORS ITS SCROLL ON THE FIRST THING IT SHOWS, so what appears between that and a button further down
// still pushes the button, and one engine (WebKit) anchors nothing at all. The button is held instead: when the content
// changes size, the scroll takes up what moved it. AT THE TOP OF THE PAGE NOTHING IS TAKEN UP: a page nobody scrolled
// does not scroll by itself.

/**
 * Holds the lowest of the buttons on screen at its place in a scrolling port.
 *
 * @param port The scrolling element, whose first child is its content.
 * @param selector The buttons to hold.
 * @returns What stops the holding; nothing where there is no content or no way to watch it.
 */
export function holdPlace(port: HTMLElement, selector: string): (() => void) | undefined {
  const content = port.firstElementChild;
  if (content === null || typeof ResizeObserver === "undefined") return undefined;
  let held: { button: Element; top: number } | null = null;

  /** Notes the button to hold, the lowest wholly on screen: what comes above it is what may push it. */
  const look = (): void => {
    const room = port.getBoundingClientRect();
    held = null;
    for (const button of port.querySelectorAll(selector)) {
      const { top, bottom } = button.getBoundingClientRect();
      if (top >= room.top && bottom <= room.bottom) held = { button, top };
    }
  };

  // AFTER THE BROWSER'S OWN ANCHORING, which a size observer runs behind: only what it left moved is taken up.
  const watch = new ResizeObserver(() => {
    if (held !== null && held.button.isConnected && port.scrollTop > 0) {
      port.scrollTop += held.button.getBoundingClientRect().top - held.top;
    }
    look();
  });
  watch.observe(content);
  port.addEventListener("scroll", look, { passive: true });
  return () => {
    watch.disconnect();
    port.removeEventListener("scroll", look);
  };
}
