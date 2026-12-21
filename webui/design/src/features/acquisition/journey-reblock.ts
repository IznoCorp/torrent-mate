// What the operator is told when « Relancer l'étape » is run and the step blocks again (row 529, D6).
//
// THE ASK ANSWERS 202 AND THE WORKER RUNS TWO SECONDS LATER. A step that fails the way it failed leaves the
// card exactly as it was, and the screen showed no sign that anything had been tried. The stream carries no
// tunnel (its events name no medium, hash or id), so the watch never reads an event for what it says: a
// `TunnelBlocked` is the moment to look again, and the card — re-read — is the answer. It is blocked « again »
// when its block is dated after the one the ask found; a tunnel that ended, or nothing heard in two minutes,
// ends the watch.
import { subscribeToEvents } from "../../lib/relay-events";

/** How long a watch waits for the step to block again: far past a worker's start and a scrape's run. */
const WATCH_MS = 120_000;
/** The events that end a tunnel's way: nothing more to say once one arrives. */
const ENDING = new Set(["TunnelClosed", "TunnelDone"]);

/**
 * Watches the stream for the step blocking again after a requeue.
 *
 * Args:
 *     options.was: When the block the ask found was dated, epoch seconds; null when it carried no date.
 *     options.reread: Reads the queue again and answers when the card is blocked now, or null when it is not.
 *     options.said: What to do when the step blocked again: tell the operator.
 *
 * Returns:
 *     Stops the watch; it stops itself once it said, when the tunnel ended or after two minutes.
 */
export function watchForReblock(options: {
  was: number | null;
  reread: () => Promise<number | null>;
  said: () => void;
}): () => void {
  let over = false;
  const unsubscribe = subscribeToEvents((event) => {
    if (over || event.replay === true) return;
    if (ENDING.has(event.type)) {
      stop();
      return;
    }
    if (event.type !== "TunnelBlocked") return;
    void options.reread().then((now) => {
      if (over || now === null || (options.was !== null && now <= options.was)) return;
      stop();
      options.said();
    });
  });
  const timer = setTimeout(() => stop(), WATCH_MS);
  /** Ends the watch, once. */
  function stop(): void {
    over = true;
    clearTimeout(timer);
    unsubscribe();
  }
  return stop;
}
