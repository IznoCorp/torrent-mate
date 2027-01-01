// A CLICK THE APPLICATION ANSWERS, AND ONE THAT IS THE BROWSER'S: on a link, a modified click asks for a tab or a
// window, which only the browser opens.

/**
 * Whether a click is the plain one, which the application answers itself; any other is the browser's (new tab).
 *
 * @param event The click.
 * @returns True for an unmodified click of the main button.
 */
export function plainClick(
  event: Pick<MouseEvent, "button" | "metaKey" | "ctrlKey" | "shiftKey" | "altKey">,
): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}
