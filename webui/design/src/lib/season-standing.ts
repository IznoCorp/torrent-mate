// WHERE ONE SEASON STANDS: its aired episodes held, on their way, or missing — never two at once.
//
// THE ONE DERIVATION EVERY SURFACE READS. « 10 manquants », « Manquants : E01–E10 » and « Récupérer la saison » stood
// beside « Demandée · copié dans la zone de tri », on the media sheet and the follow's panel, while five seasons were
// being filed (the operator, 2026-12-30). Three facts are crossed here and nowhere else:
//
// - THE COUNT the server serves: aired, held, and those of the lacking ones a release taken or a journey not ended
//   brings (`onItsWay`). All three come in one answer, so they agree with each other whenever they were read;
// - THE SEASON'S OWN RECOVERY, as its live card says it: from the ask to the count, its Plex check included, no
//   episode of it is said missing — the card may be newer than the count;
// - THE SETTLING of a season whose journey just ended, while the count is asked again (`season-settling.ts`).
//
// A SEASON NOT ASKED WHOLE keeps saying what it truly lacks beside what comes: one episode asked alone leaves the
// others missing, and the season still offers its recovery.
import i18next from "i18next";
import { heldOverTotal } from "./season-rows";

/** What is known of one season, as its surface read it. */
export type SeasonFacts = {
  /** Its aired episodes, null when nobody knows. */
  aired: number | null;
  /** Of those, the ones the library holds. */
  held: number;
  /** Of those not held, how many something brings, as served. */
  onItsWay?: number | null;
  /** The numbers of its aired episodes not held, where the surface lists them. */
  lacking?: readonly number[];
  /** Of `lacking`, the numbers something brings. */
  coming?: readonly number[];
  /** Its whole recovery's card, while it lives; `filed` once its files are in the library and its Plex check owed. */
  recovery?: { filed?: boolean };
  /** Whether its journey just ended and its count is being asked again. */
  settling?: boolean;
};

/** Where one season stands. */
export type SeasonStanding = {
  /** Aired, not held, on their way: said beside the fraction. */
  onItsWay: number;
  /** Aired, not held, and nothing brings them. */
  missing: number;
  /** Their numbers, where the surface lists them. */
  missingNumbers: readonly number[];
  /** Whether its whole recovery is under way: the row says the step, and offers no second one. */
  underWay: boolean;
};

/**
 * Says where one season stands.
 *
 * @param season What is known of it.
 * @returns Its standing.
 */
export function seasonStanding(season: SeasonFacts): SeasonStanding {
  const lacks = season.aired === null ? 0 : Math.max(0, season.aired - season.held);
  // FILED AND COUNTED: the library holds every aired episode, and the check Plex still owes is « En cours »'s to say.
  const counted = season.recovery?.filed === true && season.aired !== null && lacks === 0;
  const underWay = (season.recovery !== undefined && !counted) || season.settling === true;
  const onItsWay = Math.min(season.onItsWay ?? 0, lacks);
  const coming = new Set(season.coming ?? []);
  return {
    onItsWay,
    missing: underWay ? 0 : lacks - onItsWay,
    missingNumbers: underWay ? [] : (season.lacking ?? []).filter((number) => !coming.has(number)),
    underWay,
  };
}

/** What an aired episode says while nothing brings it: each gives way to « en cours » once its season is under way. */
const LACKING_STATES: ReadonlySet<string> = new Set(["to_grab", "pending", "unverified", "not_held"]);

/**
 * The state one episode wears, its season's standing read first: « à récupérer » never stands under a season being
 * searched, downloaded or filed.
 *
 * @param state The state its own reads give it.
 * @param standing Where its season stands.
 * @returns The state to draw.
 */
export function episodeInSeason<State extends string>(state: State, standing: SeasonStanding): State | "acquiring" {
  return standing.underWay && LACKING_STATES.has(state) ? "acquiring" : state;
}

/**
 * What is on its way, in words: « 10 en cours ».
 *
 * @param count How many episodes.
 * @returns The words, or null for none.
 */
export function onItsWaySaid(count: number | null | undefined): string | null {
  return count ? i18next.t("common.onItsWay", { count }) : null;
}

/**
 * What is held over what aired, and beside it what is on its way: « 36/46 · 10 en cours ».
 *
 * THE FRACTION IS WHAT IS HELD, on every screen: an episode that comes is never counted as there.
 *
 * @param held What the library holds.
 * @param aired What aired, null or 0 when nobody knows.
 * @param onItsWay Of the others, those something brings.
 * @returns The words.
 */
export function heldAndComing(held: number, aired: number | null | undefined, onItsWay?: number | null): string {
  return [heldOverTotal(held, aired), onItsWaySaid(onItsWay)].filter((part) => part !== null).join(" · ");
}
