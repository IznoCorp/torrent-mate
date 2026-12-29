// What is said to a page nobody looks at is said to nobody: a message lives a few seconds, and leaves unread.

/**
 * Runs something at once when the page is seen, else when it is seen again.
 *
 * @param say What to run: it says something to the reader.
 */
export function whenSeen(say: () => void): void {
  const page = globalThis.document as Document | undefined;
  if (page?.visibilityState !== "hidden") return say();
  const follow = () => {
    if (page.visibilityState === "hidden") return;
    page.removeEventListener("visibilitychange", follow);
    say();
  };
  page.addEventListener("visibilitychange", follow);
}
