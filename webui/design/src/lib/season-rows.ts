// THE SEASONS READ, and the one derivation every season row is drawn from.
//
// Two features draw season rows about one medium — the media sheet and the
// follow panel — and features never import each other. Written once here, so
// the key, the projection and the arithmetic are the same object on both
// surfaces rather than two copies that part company on the first change (§13).
import i18next from "i18next";
import { mediaReadPath, type MediaKind } from "./held-identity";
import { read } from "./query-client";
import { followKeyOfTitle, followSegment } from "./follow-key";
import type { components } from "../contract/types";
import { FOLLOWS_KEY, SEASONS_KEY } from "./query-keys";

/** What the completeness read answers for one follow. */
export type FollowCompleteness = components["schemas"]["FollowCompleteness"];

/** A show's aired episodes and, of those, the held ones: the server's one count (`completeness()`). */
export type ShowTally = components["schemas"]["ShowTally"];

/** What the seasons read answers: the catalogue, and what we hold of it. */
export type SeasonsAnswer = {
  seasons: components["schemas"]["Season"][];
  owned: Record<string, number[]>;
  /**
   * How many episodes of each season have AIRED, keyed by season number: the
   * layer's derivation from the catalogue's own dates, and the denominator of
   * every season row. The catalogue's `ep` is its TOTAL, announced episodes
   * included, which is not the same question.
   */
  aired: Record<string, number | null>;
  /**
   * The show's aired episodes and the held ones among them, as the SERVER counts them — the very figure the
   * « Incomplets » row prints (row 801). Null when the show was never catalogued.
   */
  tally: ShowTally | null;
  /**
   * How many of each season's aired episodes are held, keyed by season number: the server's count, never
   * « held number <= aired count », which counted a held episode as aired whenever a season's aired episodes are not
   * numbered 1..N (row 801). Null where `aired` is null.
   */
  heldAired: Record<string, number | null>;
  /** The numbers of each season's aired episodes the library does not hold, ascending, keyed by season number. */
  missing: Record<string, number[]>;
  /** Of those, the numbers something brings, keyed by season number; a season with none is absent. */
  onItsWay?: Record<string, number[]>;
  /** Of those, the numbers no release is taken for yet, keyed by season number: « demandés », apart from what comes. */
  onlyAsked?: Record<string, number[]>;
  /** The seasons asked whole whose request stands, no release taken yet. */
  asked?: number[];
  /** The seasons a search or a take waits or runs for now, whole or for one of their episodes. */
  searching?: number[];
};

/**
 * What the library holds of a season, or of a medium, over its total — and only over a total that is known.
 *
 * A fraction asserts a denominator. A total nobody has (no catalogue: « 5/? »), or one that is zero (« 5/0 »: an
 * unknown summed as nothing), is no denominator: the held count is printed alone, with words (row 628).
 *
 * @param held The episodes the library holds.
 * @param total The episodes aired, or null / 0 when that is not known.
 * @returns « held/total » for a known total, else the held count in words.
 */
export function heldOverTotal(held: number, total: number | null | undefined): string {
  return total != null && total > 0 ? `${held}/${total}` : i18next.t("common.heldEpisodes", { count: held });
}

/**
 * The seasons read at one address, as a query the cache and a producer share.
 *
 * @param provider The provider, as the address names it.
 * @param identifier The identifier at that provider.
 * @param kind What the address says the medium is, when it says: a film and a show can share one number.
 * @param init How the browser asks, for a read nobody waits for.
 * @returns The query's key and function.
 */
export function seasonsQuery(provider: string, identifier: string, kind?: MediaKind | null, init?: RequestInit) {
  return {
    // ITS OWN ADDRESS, never a child of the sheet's: a figure that moves asks it alone (`features/media/live.ts`).
    queryKey: [...SEASONS_KEY, provider, identifier, kind ?? null] as const,
    queryFn: async (): Promise<SeasonsAnswer> => {
      const answered = await read<Record<string, unknown>>(
        mediaReadPath({ provider, id: identifier, ...(kind ? { kind } : {}) }, "seasons"), undefined, init);
      // The catalogue is the sheet's own, so it wears the sheet's names — the
      // contract's.
      return {
        seasons: (answered.seasons ?? []) as SeasonsAnswer["seasons"],
        owned: (answered.owned ?? {}) as SeasonsAnswer["owned"],
        aired: (answered.aired ?? {}) as SeasonsAnswer["aired"],
        tally: (answered.tally ?? null) as SeasonsAnswer["tally"],
        heldAired: (answered.heldAired ?? {}) as SeasonsAnswer["heldAired"],
        missing: (answered.missing ?? {}) as SeasonsAnswer["missing"],
        onItsWay: (answered.onItsWay ?? {}) as SeasonsAnswer["onItsWay"],
        onlyAsked: (answered.onlyAsked ?? {}) as SeasonsAnswer["onlyAsked"],
        asked: (answered.asked ?? []) as SeasonsAnswer["asked"],
        searching: (answered.searching ?? []) as SeasonsAnswer["searching"],
      };
    },
  };
}

/**
 * The distinct episode numbers a season holds. A SET: an episode held twice is one episode held, and a number below
 * 1 is no episode of a season.
 *
 * @param numbers What the seasons read serves as held for the season, if anything.
 * @returns The distinct held episode numbers.
 */
function heldNumbers(numbers: readonly number[] | undefined): number[] {
  return [...new Set(numbers ?? [])].filter((one) => one >= 1);
}

/**
 * Crosses a season catalogue with what we hold, once.
 *
 * ONE DERIVATION PER QUESTION (§13). « How complete is this season » is asked on
 * the sheet, on the matrix and in the popover; the engine answered it in
 * `seasonsOf`, and this is that answer moved rather than a second one written.
 *
 * WHAT AIRED IS THE LAYER'S ANSWER, never the catalogue's total. `ep` counts
 * the episodes a provider has ANNOUNCED, and a « manquant » is an episode that
 * has aired and is not held: dividing by the total drew « 6/10 · 4 manquants »
 * over a season of which seven had aired, three episodes missing that nobody
 * could have (B-380). A season the answer gives no count for is not a season
 * that aired zero: the interface then draws « n owned » rather than « n of m ».
 *
 * WHAT IS HELD OF WHAT AIRED IS THE SERVER'S COUNT (`heldAired`), never one
 * crossed here: « held number <= aired count » assumed a season's aired episodes
 * are numbered 1..N, and drew 27 held where the « Incomplets » row said 13 over
 * a season whose aired episodes are scattered (row 801).
 *
 * @param held What the layer answered.
 * @returns One entry per season: its number, what aired, and what we hold.
 */
export function seasonsHeld(held: SeasonsAnswer | undefined): [number, number | null, number][] {
  if (held === undefined) return [];
  const owned = held.owned ?? {};
  if (held.seasons.length) {
    return held.seasons.filter((season) => season.number !== SPECIALS_SEASON).map((season) => {
      const numbers = heldNumbers(owned[String(season.number)]);
      const aired = held.aired[String(season.number)] ?? null;
      // A SEASON WITH NO AIRED COUNT has no denominator: the row says what is held in words (`heldOverTotal`),
      // and `seasonTally` leaves it out of the fraction. A season of which nothing has aired holds none of what aired.
      const own = aired === null ? numbers.length : held.heldAired?.[String(season.number)] ?? 0;
      return [season.number, aired, own];
    });
  }
  // No catalogue: the owned seasons are known, the totals are not.
  return Object.keys(owned)
    .map(Number)
    .filter((number) => number !== SPECIALS_SEASON)
    .sort((left, right) => left - right)
    .map((number) => [number, null, new Set(owned[String(number)]).size]);
}

/**
 * The figures a medium's season rows total into, once: the sheet's « Possédés », « Épisodes diffusés » and
 * « Complétude », and the follow panel's fraction.
 *
 * A PERCENTAGE'S NUMERATOR COUNTS ONLY WHAT ITS DENOMINATOR COUNTS (row 754, § 13). A season with no aired count — no
 * dated episode, or one the catalogue does not list — adds nothing to the denominator, so what is held of it adds
 * nothing to the numerator either: `apartOf` says it, apart. « 129 held of 2 aired » (6450 %) was a numerator of one
 * kind over a denominator of another. A medium with NO season dated anywhere has no denominator at all: its held
 * count stands alone, in words (row 628), and there is no percentage to exceed.
 *
 * THE SERVED TALLY WINS where the seasons read serves one with something aired: the figure is then the server's own
 * (`completeness()`, the « Incomplets » row's), printed, not summed here (row 801).
 *
 * 100 % MEANS NOTHING AIRED IS MISSING. The percentage is FLOORED: 278 held of 279 aired rounded to « 100 % » over a
 * show missing an episode (row 801); it reads 99, and 100 only when held equals aired.
 *
 * @param rows The season rows (`seasonsHeld` or `completenessHeld`).
 * @param served The seasons read's tally, when the rows come from it.
 * @returns What is held among what aired, what aired, and the first over the second as a percentage (null with
 *     nothing aired). Never above 100, BY CONSTRUCTION and not by a clamp: a season's counted figure never exceeds its aired
 *     count, and `one-figure-per-media.test.ts` pins it.
 */
export function seasonTally(rows: readonly [number, number | null, number][], served?: ShowTally | null): {
  owned: number;
  aired: number;
  percent: number | null;
} {
  const dated = rows.filter((row) => row[1] !== null);
  const counted = dated.length > 0 ? dated : rows;
  const summed = {
    owned: counted.reduce((accumulator, element) => accumulator + element[2], 0),
    aired: dated.reduce((accumulator, element) => accumulator + (element[1] ?? 0), 0),
  };
  const { owned, aired } = served != null && served.aired > 0 ? served : summed;
  return { owned, aired, percent: aired ? Math.floor((owned / aired) * 100) : null };
}

/**
 * The held episodes a medium's figures do NOT count, and say apart (row 754, § 13).
 *
 * A held episode is outside the count when its season has no aired count (no dated episode, or a season the catalogue
 * does not list) or when the server does not count it among what aired of its season. They are counted here and drawn
 * on their own line; they are never added to « Possédés ». A medium with no season dated anywhere has no count to be
 * outside of, so nothing is apart.
 *
 * A SEASON ROW NEVER CLAIMS A CAUSE IT CANNOT KNOW. Three cases, no more: a season the catalogue does not list says
 * « hors catalogue » (the seasons read serves it, `offCatalogueBySeason`); a season with no aired count says « sans date
 * de diffusion » — certain, none of its episodes is dated; a season with an aired count says « non comptés » of the held
 * episodes the server's `heldAired` does not count: catalogued, and not aired (undated, or announced).
 *
 * @param held What the seasons read answered.
 * @returns `total`: every held episode outside the count. `undated`: for a season with no aired count, how many of its
 *     held episodes are catalogued (not « hors catalogue »). `uncounted`: for a season with an aired count, how many of
 *     its held episodes lie beyond it and are catalogued. Both keyed by season number; a season with none
 *     is absent.
 */
export function apartOf(held: SeasonsAnswer | undefined): {
  total: number;
  undated: Record<string, number>;
  uncounted: Record<string, number>;
} {
  const seasons = (held?.seasons ?? []).filter((season) => season.number !== SPECIALS_SEASON);
  const undated: Record<string, number> = {};
  const uncounted: Record<string, number> = {};
  if (!seasons.some((season) => held?.aired[String(season.number)] != null)) return { total: 0, undated, uncounted };
  let total = 0;
  for (const season of seasons) {
    const numbers = heldNumbers(held?.owned?.[String(season.number)]);
    const aired = held?.aired[String(season.number)] ?? null;
    const apart = numbers.length - (aired === null ? 0 : held?.heldAired?.[String(season.number)] ?? 0);
    total += apart;
    const catalogued = apart - (season.offCatalogue?.length ?? 0);
    if (catalogued > 0) (aired === null ? undated : uncounted)[String(season.number)] = catalogued;
  }
  return { total, undated, uncounted };
}

/**
 * SEASON 0 IS THE SPECIALS, NOT A SEASON (row 599, preprod D-03). Providers file the
 * extras of a show under number 0: counting it made a show of 14 seasons read « Saisons 15 »
 * and drew « Saison 0 · 0/? » with « Récupérer la saison 0 ». It is left out of every row
 * this module derives — hidden, not shown apart — so no surface counts it or offers its take.
 */
const SPECIALS_SEASON = 0;

/**
 * How many held numbers of each season the catalogue does not list, once.
 *
 * THE ENGINE'S ANSWER (BK7), never a second count: the seasons read serves each
 * season's held numbers its catalogue lacks, and both season rows — the media
 * sheet's and the follow panel's — draw « hors catalogue (n) » from this. They
 * are not in the fraction, which stays on what aired (B-380), so a season of
 * which twenty aired and twenty-four are held reads 20/20 and says the four.
 *
 * @param held What the layer answered.
 * @returns The count, keyed by season number; a season with none is absent.
 */
export function offCatalogueBySeason(held: SeasonsAnswer | undefined): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const season of held?.seasons ?? []) {
    const count = season.offCatalogue?.length ?? 0;
    if (count > 0) counts[String(season.number)] = count;
  }
  return counts;
}

/**
 * A follow's completeness, as a query the cache and a producer share.
 *
 * ONE COMPLETENESS (NE-DOIT-PAS-1, § 13): for a FOLLOWED series, the season
 * figures of the follow sheet and of the Médiathèque sheet both read the
 * engine's own matrix. A series nobody follows has no follow to ask it of, and
 * keeps the figures `seasonsHeld` crosses from its seasons read.
 *
 * THE CACHE IS KEYED BY THE FOLLOW'S OWN KEY under the title a surface holds it by: two follows may share one.
 * Asked with no key, its queryKey is every follow's of that title — what an invalidation names.
 *
 * @param title The follow, as the surface holds it.
 * @param followKey The follow's key (K3-G1), where the surface holds it; crossed from the title otherwise.
 * @returns The query's key and function.
 */
export function completenessQuery(title: string, followKey: string | null = null) {
  return {
    queryKey: [...FOLLOWS_KEY, title, "completeness", ...(followKey === null ? [] : [followKey])] as const,
    queryFn: async (): Promise<FollowCompleteness> => {
      const key = followKey ?? await followKeyOfTitle(title);
      if (key === null) throw new Error(`no provider identity names ${title}`);
      return read<FollowCompleteness>(`/api/v1/acquisition/followed/${followSegment(key)}/completeness`);
    },
  };
}

/**
 * The completeness answer as the season rows `seasonsHeld` returns.
 *
 * A season with nothing aired is kept, at zero: the sheets draw it « à venir ».
 * An answer from no catalogue (`unknown`) has no season to give.
 *
 * @param answer What the completeness read answered.
 * @returns One entry per season: its number, what aired, and what we hold.
 */
export function completenessHeld(answer: FollowCompleteness | undefined): [number, number | null, number][] {
  if (answer === undefined) return [];
  return answer.seasons
    .filter((season) => season.season !== SPECIALS_SEASON)
    .map((season) => [season.season, season.total, Math.min(season.owned, season.total)]);
}

/**
 * How many episodes of each season something brings, from the read its counts come from.
 *
 * THE COUNTS AND WHAT COMES ARE ONE ANSWER'S: a follow's completeness for a followed show, the seasons read for the
 * rest. Crossed from two reads of two moments, an episode would be held and on its way, or neither.
 *
 * @param completeness What the follow's completeness answered; undefined for a show nobody follows.
 * @param held What the seasons read answered.
 * @returns The count, keyed by season number; a season with none is absent.
 */
export function comingBySeason(
  completeness: FollowCompleteness | undefined, held: SeasonsAnswer | undefined,
): Record<number, number> {
  const counts = completeness !== undefined
    ? completeness.seasons.map((one) => [one.season, one.onItsWay ?? 0] as const)
    : Object.entries(held?.onItsWay ?? {}).map(([season, numbers]) => [Number(season), numbers.length] as const);
  return Object.fromEntries(counts.filter(([season, count]) => season !== SPECIALS_SEASON && count > 0));
}

/**
 * How many episodes of a show something brings.
 *
 * @param coming What `comingBySeason` answered.
 * @returns The total.
 */
export function comingInAll(coming: Record<number, number>): number {
  return Object.values(coming).reduce((sum, count) => sum + count, 0);
}

/** What of a follow the take of a season reads. */
export type FollowSaid = { status?: string; searchUnderWay?: string | null; onItsWay?: number | null };

// The status of a follow whose own pass waits its turn, or runs.
const VERIFYING_STATUS = "verifying";

/** What a show is asked for and no release is taken for yet. */
export type SeasonAsks = Partial<Pick<SeasonsAnswer, "asked" | "searching" | "missing" | "onItsWay">> & {
  /** How many episodes of each season are only asked; a season with none is absent. */
  onlyAsked?: Record<number, number>;
  /** The seasons the completeness says asked and the seasons read neither asked nor searched: not caught up yet. */
  unsettled?: number[];
  /** The follow counts more on their way than the reads of the seasons do: those are of before, every season is. */
  behind?: boolean;
  /** The follow says it is being verified or searched. */
  followSearched?: boolean;
};

/**
 * What a show is asked for, its counts from the very answer `comingBySeason` takes what comes from.
 *
 * TWO ANSWERS OF TWO INSTANTS said « 16 en cours » of seasons only asked, until the second came (preprod, 2026-12-31). // french-ok: operator's screen
 *
 * @param completeness What the follow's completeness answered; undefined for a show nobody follows.
 * @param held What the seasons read answered.
 * @param heldFailed Whether the last seasons read failed: its answer of before will not catch up.
 * @param follow The follow as the list holds it; undefined for a show nobody follows, or when its read failed.
 * @param completenessFailed Whether the last completeness read failed: it will not catch up either.
 * @returns The asks.
 */
export function asksOf(
  completeness: FollowCompleteness | undefined, held: SeasonsAnswer | undefined, heldFailed = false,
  follow?: FollowSaid, completenessFailed = false,
): SeasonAsks {
  const counts = completeness !== undefined
    ? completeness.seasons.map((one) => [one.season, one.onlyAsked ?? 0] as const)
    : Object.entries(held?.onlyAsked ?? {}).map(([season, numbers]) => [Number(season), numbers.length] as const);
  // THE TWO READS LAND APART: the count of asked episodes came before the searches it goes with, and the take flashed.
  const unsettled = completeness === undefined || held === undefined || heldFailed ? [] : counts
    // Only a season it lists as lacking episodes can catch up: with its provider silent it lists none, for as long.
    .filter(([season, count]) => count > 0 && Boolean(held.missing?.[season]?.length)
      && !held.onlyAsked?.[season]?.length && !held.searching?.includes(season))
    .map(([season]) => season);
  // THE FOLLOW SAYS THE SEARCH OVER BEFORE THE TWO OTHER READS CATCH UP, and the take flashed over seasons it had just
  // asked or taken. What it counts on its way and they do not yet says so.
  const counting = completeness?.seasons.reduce((sum, one) => sum + (one.onItsWay ?? 0), 0) ?? 0;
  return {
    unsettled,
    behind: !completenessFailed && (follow?.onItsWay ?? 0) > counting,
    followSearched: follow !== undefined && (follow.searchUnderWay != null || follow.status === VERIFYING_STATUS),
    asked: held?.asked, searching: held?.searching, missing: held?.missing, onItsWay: held?.onItsWay,
    onlyAsked: Object.fromEntries(counts.filter(([season, count]) => season !== SPECIALS_SEASON && count > 0)),
  };
}

/**
 * Whether the seasons read says a season missing: an aired episode of it that nothing brings, its request not standing.
 *
 * NOT ASKED ANY MORE IS NOT MISSING: a release taken for it leaves the asks too, and it comes.
 *
 * @param asks What `asksOf` answered.
 * @param season The season's number.
 * @returns It; false until the seasons are read.
 */
export function saidMissing(asks: SeasonAsks | undefined, season: number): boolean {
  if (asks?.asked === undefined || asks.asked.includes(season)) return false;
  const coming = asks.onItsWay?.[String(season)] ?? [];
  return (asks.missing?.[String(season)] ?? []).some((number) => !coming.includes(number));
}

/**
 * What of one season is only asked: how many episodes, whether a search or a take waits or runs for it now, whether
 * the reads that say it still disagree, and whether the follow says it is searched.
 *
 * @param asks What `asksOf` answered.
 * @param season The season's number.
 * @returns The four, as `seasonStanding` reads them.
 */
export function askedOf(
  asks: SeasonAsks | undefined, season: number,
): { onlyAsked: number; searching: boolean; unsettled: boolean; followSearched: boolean } {
  return {
    onlyAsked: asks?.onlyAsked?.[season] ?? 0,
    searching: asks?.searching?.includes(season) === true,
    unsettled: asks?.behind === true || asks?.unsettled?.includes(season) === true,
    followSearched: asks?.followSearched === true,
  };
}

/**
 * Of the episodes on their way, how many are only asked, their season whole or by themselves.
 *
 * @param asks What `asksOf` answered.
 * @returns The count.
 */
export function onlyAskedInAll(asks: SeasonAsks | undefined): number {
  return Object.values(asks?.onlyAsked ?? {}).reduce((sum, count) => sum + count, 0);
}
