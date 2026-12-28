// A follow's folder stopped on an error: posed, and abandoned
// without ending the follow.
import { mockState } from "../state";
import { forgetLadder } from "./ladder";
import { releasesFor } from "./releases-of";
import type { HeldCard } from "../held-card";

/** A card as the layer holds it, before the wire (K4b-G1, G2). */
type QueueCard = HeldCard;

/**
 * « Abandonner » on a FOLLOW's folder: quarantined, and the follow goes on.
 *
 * The release it held joins the ones already tried, which the release read no
 * longer offers, and the medium is back in flight on « cherché » — another
 * release will be searched (§14.1). A one-off arrival's card closes instead.
 *

 * @param title The folder.
 * @param followed Whether a follow asked for a card — the staging area's own match.
 * @returns Whether the folder was a follow's, and was put back to be searched.
 */
export function backToSearch(title: string, followed: (card: QueueCard) => boolean): boolean {
  const state = mockState();
  const found = state.moving.find((card) => card.title === title);
  if (found === undefined || !followed(found)) return false;
  const [release] = releasesFor(title);
  if (release !== undefined) {
    state.triedReleases[title] = [...(state.triedReleases[title] ?? []), String(release.name ?? "")];
  }
  state.moving = state.moving.filter((card) => card !== found);
  forgetLadder(title);
  const { failedStep, chip, ...searched } = found;
  void failedStep;
  void chip;
  state.inFlight = [{ ...searched, strip: [0, 0, 0, 0, 0] }, ...state.inFlight];
  return true;
}
