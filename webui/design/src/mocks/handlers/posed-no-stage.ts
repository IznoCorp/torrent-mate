// A journey no stage is recorded for — posed for the harness (row 758).
//
// The server serves a journey as the stages its tunnel recorded; a tunnel that has recorded none (« Les Groos »,
// the rehearsal's finding 7) answers an empty list, and the journey sheet used to draw an empty bar under the title.
// A DERIVATION, SHOWN AS ONE: no seeded medium has an empty journey, so the layer answers one for the title it is
// told, until the next reset. ONLY THE JOURNEY ANSWERS EMPTY: the card keeps the ladder it was laid with, as a
// server's card does — a card strip drawn from no rung is a crash, not a state.
import { mockState } from "../state";
import { keyTitle } from "../held-card";

/**
 * Makes one acquisition's journey answer with no stage, until the layer is next reset.
 *
 * @param title The acquisition's title.
 */
export function poseNoStage(title: string): void {
  mockState().noStageTitles.push(title);
}

/**
 * Whether the journey a key names was posed with no stage.
 *
 * @param key The journey's acquisition key.
 * @returns True when its title was posed.
 */
export function hasNoStage(key: string): boolean {
  return mockState().noStageTitles.includes(keyTitle(key));
}
