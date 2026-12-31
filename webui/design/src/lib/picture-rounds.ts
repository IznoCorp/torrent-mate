// WHEN THE PICTURES THAT FAILED ARE ASKED AGAIN: each time the link with the server is back.
//
// A picture asked while the server restarted, or while the phone had no network, failed for as long as the page
// lived: every open phone kept the initials in place of its posters after each deployment (preprod, 2026-12-31).
// What fails in a round waits for the next one, so a picture nobody serves is asked once a return, never in a loop.
//
// IT KNOWS NO PICTURE. Who draws one says here that it wants to be told; the boot says when.

let round = 0;
const listeners = new Set<() => void>();

/**
 * Subscribes to the rounds.
 *
 * @param listener What to call when the pictures that failed may be asked again.
 * @returns The unsubscribe.
 */
export function subscribeToPictureRounds(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Reads the round under way.
 *
 * @returns Its number.
 */
export function pictureRound(): number {
  return round;
}

/** Opens a round: the link is back, and what failed without it may be here now. */
export function askPicturesAgain(): void {
  round += 1;
  for (const listener of [...listeners]) listener();
}
