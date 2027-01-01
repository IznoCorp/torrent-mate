// WHAT STAYS OVER A LIST AS IT SCROLLS: the lens bar, stuck at the top of the port.
//
// A row taken to the top of the port stands UNDER it, so a journey to a row stops
// below it, and the first row read is the first one below it.

/**
 * How much of the port's top the lens bar covers.
 *
 * @param port The scroller.
 * @returns The height, in pixels; 0 on a page without one.
 */
export function stickyHead(port: HTMLElement | null): number {
  const tabs = port?.querySelector<HTMLElement>('[data-part="view/tabs"]')?.offsetHeight ?? 0;
  return tabs + (port?.querySelector<HTMLElement>('[data-part="table/head"]')?.offsetHeight ?? 0);
}
