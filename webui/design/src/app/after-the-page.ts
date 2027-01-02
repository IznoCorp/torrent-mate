// The page a person opened is read first, whatever the frame reads for itself after it.
import type { QueryClient } from "@tanstack/react-query";

/** How long the frame lets a slow page go first, in milliseconds. */
export const PAGE_FIRST_MS = 1500;

/**
 * Calls back once the reads the page opened asked have ended, or when it took too long.
 *
 * THE PAGE ASKS IN THE DRAWING THAT CALLS THIS: what is being read a moment later is the page's. Told once.
 *
 * @param client The cache the page reads through.
 * @param served Called once.
 * @returns Stops waiting.
 */
export function afterThePage(client: QueryClient, served: () => void): () => void {
  let looking: ReturnType<typeof setTimeout> | undefined;
  const stop = () => {
    clearTimeout(looking);
    clearTimeout(last);
    unsubscribe();
  };
  const serve = () => {
    stop();
    served();
  };
  // LOOKED AT A MOMENT LATER: what an answer draws may ask for the next one.
  const look = () => {
    clearTimeout(looking);
    looking = setTimeout(() => { if (client.isFetching() === 0) serve(); }, 0);
  };
  const last = setTimeout(serve, PAGE_FIRST_MS);
  const unsubscribe = client.getQueryCache().subscribe((event) => {
    if (event.type === "updated" && event.action.type !== "fetch") look();
  });
  look();
  return stop;
}
