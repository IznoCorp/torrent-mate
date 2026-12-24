// What a follow's last search found, said once for the two screens that say it: the card of « Suivis » and the
// releases screen of the same follow (row 857) — two features, so it lives here (invariant 7). Each says it from the follow the server serves — its verdict flags
// and its `searchRefusals` — so the two never word one fact two ways.
//
// THE SET OF ACCEPTED AUDIO IS THE SERVER'S (`acceptedAudio`), as the search ran with it: the client never guesses
// what the profile or the general setting accepts.
import type { TFunction } from "i18next";
import type { components } from "../contract/types";
import { momentOf } from "./clock";
import { searchHoldSentence } from "./search-hold";

type Follow = components["schemas"]["Follow"];

type SearchRefusals = NonNullable<Follow["searchRefusals"]>;

/** The cause a search names when no release carried the audio it accepts. */
const LANGUAGE_CAUSE = "language";

/** Two digits, as a season or an episode is numbered in a release name. */
const twoDigits = (value: number): string => String(value).padStart(2, "0");

/**
 * The row a refused search was of, as a release name numbers it: `S02E03`, or `S02` for a whole season.
 *
 * @param season The row's season.
 * @param episode The row's episode, undefined for a season row.
 * @returns The code.
 */
function rowCode(season: number, episode: number | undefined): string {
  return episode === undefined ? `S${twoDigits(season)}` : `S${twoDigits(season)}E${twoDigits(episode)}`;
}

/**
 * What a concluded search that kept nothing says, when one cause accounts for every release found.
 *
 * Nothing found on the trackers says so; every release refused for its audio says how many and which set the
 * profile accepted (French alone, French or French subtitles, any other set). Any other mix says nothing here: the
 * card keeps today's sentence.
 *
 * @param refusals What the search stored.
 * @param t The translation function.
 * @returns The sentence, or null.
 */
export function refusalVerdict(refusals: SearchRefusals, t: TFunction): string | null {
  if (refusals.rawCount === 0) return t("screens.acquisition.noReleaseOnTrackers");
  if (!refusedOnLanguage({ searchRefusals: refusals })) return null;
  const count = refusals.rawCount;
  const accepted = [...refusals.acceptedAudio].sort().join(",");
  if (accepted === "VF") return t("screens.acquisition.refused.language.vf", { count });
  if (accepted === "VF,VOSTFR") return t("screens.acquisition.refused.language.vfVostfr", { count });
  return t("screens.acquisition.refused.language.profile", { count });
}

/**
 * What the follow's latest refused search says, naming its row and its hour on a show.
 *
 * A show has many rows, and the follow serves the refusal of the one searched last: the sentence names that row and
 * when it ran, so it never passes for the search of the row a screen shows. A film has one row: nothing to name.
 *
 * @param follow The follow.
 * @param t The translation function.
 * @returns The sentence, or null when the follow serves no refusal one cause accounts for.
 */
export function refusalSentence(follow: Pick<Follow, "searchRefusals">, t: TFunction): string | null {
  const refusals = follow.searchRefusals;
  if (refusals === undefined) return null;
  const verdict = refusalVerdict(refusals, t);
  if (verdict === null || refusals.season === undefined) return verdict;
  const row = rowCode(refusals.season, refusals.episode);
  return refusals.searchedAt === undefined
    ? t("screens.acquisition.lastRefusedSearchRow", { row, verdict })
    : t("screens.acquisition.lastRefusedSearch", { row, moment: momentOf(refusals.searchedAt), verdict });
}

/**
 * Whether the follow's last search found releases and refused every one for its audio — the profile is then the way
 * out, as a link: nothing found on the trackers is no matter of the profile.
 *
 * @param follow The follow.
 * @returns True when one cause, the language, accounts for every release found.
 */
export function refusedOnLanguage(follow: Pick<Follow, "searchRefusals">): boolean {
  const refusals = follow.searchRefusals;
  if (refusals === undefined || refusals.rawCount === 0) return false;
  return refusals.causes.find((one) => one.cause === LANGUAGE_CAUSE)?.count === refusals.rawCount;
}

/**
 * What a pending follow says of its last search, from what the server serves — never one sentence for all.
 *
 * Releases exist and the profile rejects them all (`allFiltered`) wins; then a search that concluded nothing about
 * what the trackers hold (`searchInconclusive`: an outage, a broken key — never « rien trouvé »); then a search that
 * found nothing; else it was not searched yet. Where the server says what refused the releases, or that the trackers
 * returned none, that sentence stands in for the bare one.
 *
 * @param follow The pending follow.
 * @param t The translation function.
 * @returns The sentence for its last outcome.
 */
export function outcomeSentence(follow: Follow, t: TFunction): string {
  // ON THE CARD THE VERDICT IS A SENTENCE AMONG OTHERS (the next search follows it): it ends as one.
  const verdict = refusalSentence(follow, t);
  const refused = verdict === null ? null : t("screens.acquisition.verdictSentence", { verdict });
  if (follow.allFiltered === true) return refused ?? t("screens.acquisition.noConformRelease");
  // WHAT HOLDS THE SEARCH, when a tracker does (row 948): the card's « cherché » sentence, word for word.
  const held = follow.searchHold == null ? null : searchHoldSentence(follow.searchHold.reason, follow.searchHold.tracker, t);
  if (held !== null) return held;
  if (follow.searchInconclusive === true) return t("screens.acquisition.searchInconclusive");
  if (follow.searches > 0) return refused ?? t("surfaces.card.searchVerdictBare");
  return t("screens.acquisition.notSearchedYet");
}
