// What the operator is told when « Relancer l'étape » is run and the step blocks again (row 529, D6).
//
// THE ASK ANSWERS 202 AND THE WORKER RUNS TWO SECONDS LATER. A step that fails the way it failed leaves the
// card exactly as it was, and the screen showed no sign that anything had been tried. THE STREAM NAMES NO
// TUNNEL (its events carry no medium, hash or id), so no event is read for what it says, whose it is or
// whether it ends this tunnel: a `TunnelBlocked` is only the moment to look again, and the card, re-read by its
// own subject, is the answer. It is blocked « again » when its block is dated after the ask. Nothing but the
// card ends the watch early (a closed or finished card re-reads as no block), and two minutes bound it.
import { subscribeToEvents } from "../../lib/relay-events";

/** How long a watch waits for the step to block again: far past a worker's start and a scrape's run. */
const WATCH_MS = 120_000;

/** The watches in progress, by journey: one ask replaces the one before it. */
const watching = new Map<string, () => void>();

/**
 * Watches the stream for the step blocking again after a requeue.
 *
 * ONE WATCH PER JOURNEY: a second ask of the same journey ends the first, so one re-block is said once.
 *
 * Args:
 *     options.key: The journey's key, what one watch is told apart by.
 *     options.after: The instant, epoch seconds, a block must be dated after to be a new one: the block the
 *         ask found, or the ask's own time when the card carried none.
 *     options.reread: Reads the queue again and answers when the card is blocked now, or null when it is not
 *         (closed, finished, or carrying no date).
 *     options.said: What to do when the step blocked again: tell the operator.
 *
 * Returns:
 *     Stops the watch; it stops itself once it said, and after two minutes.
 */
export function watchForReblock(options: {
  key: string;
  after: number;
  reread: () => Promise<number | null>;
  said: () => void;
}): () => void {
  watching.get(options.key)?.();
  let over = false;
  const unsubscribe = subscribeToEvents((event) => {
    if (over || event.replay === true || event.type !== "TunnelBlocked") return;
    void options.reread().then((now) => {
      if (over || now === null || now <= options.after) return;
      stop();
      options.said();
    });
  });
  const timer = setTimeout(() => stop(), WATCH_MS);
  /** Ends the watch, once, and forgets it. */
  function stop(): void {
    over = true;
    clearTimeout(timer);
    unsubscribe();
    if (watching.get(options.key) === stop) watching.delete(options.key);
  }
  watching.set(options.key, stop);
  return stop;
}
