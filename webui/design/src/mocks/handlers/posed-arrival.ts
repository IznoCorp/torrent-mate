// A download complete and in no tunnel — posed for the harness (row 403).
//
// The backend serves it from the wanted row and the client's progress: « téléchargement »
// done, « arrivé » not reached (`personalscraper/app/tunnels/read_model.py`). With the
// automatic trigger on, the next arrival tick opens its tunnel; off, nothing takes it.
import type { components } from "../../contract/types";
import { forgetLadder, ladderOf, rungIndex } from "./ladder";

type Rung = components["schemas"]["JourneyStage"];

// The rung no tunnel has reached yet, and its state.
const ARRIVED: Rung["rung"] = "arrived";
const PENDING: Rung["state"] = "pending";

/**
 * Poses each acquisition's download complete, its tunnel not opened, until the layer is next reset —
 * a derivation, shown as one.
 *
 * @param subjects The acquisitions, by key.
 */
export function poseCompleteDownloads(subjects: string[]): void {
  for (const subject of subjects) {
    forgetLadder(subject);
    ladderOf(subject, { current: rungIndex(ARRIVED), state: PENDING });
  }
}
