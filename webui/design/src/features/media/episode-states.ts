// The episode states the server derived for a followed show, keyed for the season list.
//
// ONE DERIVATION OF AN EPISODE'S STATE, and it is the server's (`states.py`: « every surface reads
// it »). The sheet's list used to cross the owned numbers itself — held, else « à récupérer » —
// which says « à récupérer » of an episode nobody ever searched for. A followed show reads the
// completeness answer instead; a medium nobody follows has no follow to ask and keeps the
// ownership crossing.
import type { FollowCompleteness } from "../../lib/season-rows";
import type { EpisodeStateName } from "./episode-legend";

// GRABBED ON A TORRENT KEPT FOR SEEDING ONLY (row 866): the server says it (`kept`), the sheet words it as its own
// state — never « en cours d'acquisition », which promised a filing that will not come.
const KEPT = "kept";

/** Season number, then episode number, to the state the server derived. */
export type ServedEpisodeStates = Record<number, Record<number, EpisodeStateName>>;

/**
 * The states a completeness answer holds, by season and episode.
 *
 * `absorbed` — an episode carried by a season row — is « in motion », which the card says as
 * `acquiring` (`states.py`, the follow-status mapping): the interface has no word of its own for it.
 *
 * @param answer What the follow's completeness read answered; undefined while it is out.
 * @returns The states, or undefined when nothing is known (the read not landed, or no catalogue cached).
 */
export function servedEpisodeStates(answer: FollowCompleteness | undefined): ServedEpisodeStates | undefined {
  if (answer === undefined || answer.source === "unknown") return undefined;
  const served: ServedEpisodeStates = {};
  for (const season of answer.seasons) {
    served[season.season] = Object.fromEntries(
      season.episodes.map((episode) => [episode.episode, episode.kept === true ? KEPT : episode.state === "absorbed" ? "acquiring" : episode.state]),
    );
  }
  return served;
}
