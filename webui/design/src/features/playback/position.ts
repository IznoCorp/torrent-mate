// Where a playback stands at an instant, from the place and the moment the server said (`positionMs`, `positionAt`).
// The bar moves by itself between two reads; only `playing` moves it.
import type { Schemas } from "../../lib/contract-schemas";

type Placed = Pick<Schemas["Playback"], "state" | "positionMs" | "positionAt" | "durationMs">;

/**
 * The place reached.
 *
 * @param playback What the server said.
 * @param now The instant asked about, epoch seconds.
 * @returns Milliseconds from the start, never past the end.
 */
export function positionNow(playback: Placed, now: number): number {
  const moved = playback.state === "playing" ? Math.max(0, now - playback.positionAt) * 1000 : 0;
  const place = playback.positionMs + moved;
  return playback.durationMs == null ? place : Math.min(place, playback.durationMs);
}
