// WHERE ONE SEASON STANDS: its aired episodes held, on their way, or missing — never two at once.
//
// THE ONE DERIVATION EVERY SURFACE READS. « 10 manquants », « Manquants : E01–E10 » and « Récupérer la saison » stood
// beside « Demandée · copié dans la zone de tri », on the media sheet and the follow's panel, while five seasons were
// being filed (the operator, 2026-12-30). Three facts are crossed here and nowhere else:
//
// - THE COUNT the server serves: aired, held, and those of the lacking ones a release taken or a journey not ended
//   brings (`onItsWay`). All three come in one answer, so they agree with each other whenever they were read;
// - THE SEASON'S OWN RECOVERY, as its live card says it: from the ask to the count, its Plex check included, no
//   episode of it is said missing — the card may be newer than the count. Filed and counted, its Plex check is still
//   said, as « En cours » says it;
// - ITS REQUEST, which stands after a search that found nothing and has then no card: asked, never missing, and asked
//   again at a tap;
// - ITS EPISODES ASKED BY THEMSELVES: asked, never missing. Asked or missing, the season is offered until a search
//   waits or runs for it.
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
  /** Of `onItsWay`, how many are only asked: no release is taken for them yet. */
  onlyAsked?: number;
  /** Whether a search or a take waits or runs now, for the season or for one of its episodes. */
  searching?: boolean;
  /** Whether the reads that say it asked and searched still disagree: no take is offered until they agree. */
  unsettled?: boolean;
  /**
   * Whether the follow says it is being verified or searched: no take is offered, unless the season is known to have
   * found nothing and nothing searches it.
   */
  followSearched?: boolean;
  /** The numbers of its aired episodes not held, where the surface lists them. */
  lacking?: readonly number[];
  /** Of `lacking`, the numbers something brings. */
  coming?: readonly number[];
  /** Its whole recovery's card, while it lives; `filed` once its files are in the library and its Plex check owed. */
  recovery?: { filed?: boolean; waits?: boolean; removed?: boolean; foundNothing?: boolean };
};

/** Where one season stands. */
export type SeasonStanding = {
  /** Aired, not held, on their way: said beside the fraction. */
  onItsWay: number;
  /** Of these, the ones only asked: said apart, « 3 demandés ». */ // french-ok: the UI's words
  onlyAsked: number;
  /** Aired, not held, and nothing brings them. */
  missing: number;
  /** Aired, not held, and no figure read yet counts them on their way, their season asked or not. */
  uncovered: number;
  /** Their numbers, where the surface lists them. */
  missingNumbers: readonly number[];
  /** Whether its whole recovery is under way: the row says the step, and offers no second one. */
  underWay: boolean;
  /** Whether that recovery takes something: one whose search kept nothing has nothing coming. */
  taking: boolean;
  /** Whether the row says where its recovery stands: under way, at its Plex check, or asked and waiting for a search. */
  said: boolean;
  /** Whether a search or a take waits or runs now, for it or for one of its episodes. */
  searching: boolean;
  /** Whether « Récupérer la saison » has something to do: something missing, or asked with no search under way. */
  takeable: boolean;
  /** Whether a search pass, or a read still to catch up, alone withholds the act: it comes back. */
  searchedOnly: boolean;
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
  const waits = season.recovery?.waits === true;
  // ITS TORRENT REMOVED, nothing brings it: said, counted missing and offered again.
  const removed = season.recovery?.removed === true;
  const underWay = season.recovery !== undefined && !counted && !waits && !removed;
  const asked = underWay || waits;
  const onItsWay = Math.min(season.onItsWay ?? 0, lacks);
  const onlyAsked = Math.min(season.onlyAsked ?? 0, onItsWay);
  const coming = new Set(season.coming ?? []);
  const unsettled = season.unsettled === true;
  // ITS REQUEST STANDING IS SEARCHED AGAIN like any other: a seasons read that still says a search under way over a
  // season asked and taken since offered it for a moment.
  const waitsIdle = waits && season.searching !== true;
  const foundNothing = (waits || onlyAsked > 0) && season.searching !== true;
  const followHolds = season.followSearched === true && !foundNothing;
  const offered = waitsIdle || ((lacks > onItsWay || onlyAsked > 0) && season.searching !== true) || season.aired === null || lacks === 0;
  const takeable = !underWay && !unsettled && !followHolds && offered;
  return {
    onItsWay,
    onlyAsked,
    missing: asked ? 0 : lacks - onItsWay,
    uncovered: lacks - onItsWay,
    missingNumbers: asked ? [] : (season.lacking ?? []).filter((number) => !coming.has(number)),
    underWay,
    taking: underWay && season.recovery?.foundNothing !== true,
    searching: season.searching === true,
    said: season.recovery !== undefined && (underWay || counted || ((waits || removed) && (season.aired === null || lacks > 0))),
    takeable,
    searchedOnly: !takeable && !underWay
      && (unsettled || (followHolds && offered) || (season.searching === true && onlyAsked === 0 && lacks > onItsWay)),
  };
}

/** What an aired episode says while nothing brings it: each gives way to « en cours » once its season is under way. */
const LACKING_STATES: ReadonlySet<string> = new Set(["to_grab", "pending", "unverified", "not_held"]);

/**
 * The state one episode wears, its season's standing read first: « à récupérer » never stands under a season being
 * searched, downloaded or filed. A search that kept nothing takes nothing: its episodes keep their own state.
 *
 * @param state The state its own reads give it.
 * @param standing Where its season stands.
 * @returns The state to draw.
 */
export function episodeInSeason<State extends string>(state: State, standing: SeasonStanding): State | "acquiring" {
  return standing.taking && LACKING_STATES.has(state) ? "acquiring" : state;
}

/**
 * What is on its way, in words: « 10 en cours », and what is only asked beside it: « 10 en cours · 8 demandés ».
 *
 * @param count How many episodes, those only asked included.
 * @param asked Of them, how many are only asked, no release taken for them yet.
 * @returns The words, or null for none.
 */
export function onItsWaySaid(count: number | null | undefined, asked?: number | null): string | null {
  const only = Math.min(asked ?? 0, count ?? 0);
  const coming = (count ?? 0) - only;
  const said = [coming > 0 ? i18next.t("common.onItsWay", { count: coming }) : null, only > 0 ? i18next.t("common.onlyAsked", { count: only }) : null]
    .filter((part) => part !== null);
  return said.length > 0 ? said.join(" · ") : null;
}

/**
 * What is held over what aired, and beside it what is on its way: « 36/46 · 10 en cours ».
 *
 * THE FRACTION IS WHAT IS HELD, on every screen: an episode that comes is never counted as there.
 *
 * @param held What the library holds.
 * @param aired What aired, null or 0 when nobody knows.
 * @param onItsWay Of the others, those something brings.
 * @param asked Of these, those only asked.
 * @returns The words.
 */
export function heldAndComing(
  held: number, aired: number | null | undefined, onItsWay?: number | null, asked?: number | null,
): string {
  return [heldOverTotal(held, aired), onItsWaySaid(onItsWay, asked)].filter((part) => part !== null).join(" · ");
}
