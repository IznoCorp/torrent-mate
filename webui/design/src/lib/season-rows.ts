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

/** What the completeness read answers for one follow. */
export type FollowCompleteness = components["schemas"]["FollowCompleteness"];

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
 * @returns The query's key and function.
 */
export function seasonsQuery(provider: string, identifier: string, kind?: MediaKind | null) {
  return {
    queryKey: ["/api/v1/media", provider, identifier, kind ?? null, "seasons"] as const,
    queryFn: async (): Promise<SeasonsAnswer> => {
      const answered = await read<Record<string, unknown>>(
        mediaReadPath({ provider, id: identifier, ...(kind ? { kind } : {}) }, "seasons"));
      // The catalogue is the sheet's own, so it wears the sheet's names — the
      // contract's.
      return {
        seasons: (answered.seasons ?? []) as SeasonsAnswer["seasons"],
        owned: (answered.owned ?? {}) as SeasonsAnswer["owned"],
        aired: (answered.aired ?? {}) as SeasonsAnswer["aired"],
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
 * How many of a season's held episodes its aired count counts: the first `aired` ones, the same reading the
 * season's cells make.
 *
 * @param numbers The distinct held numbers (`heldNumbers`).
 * @param aired How many episodes of the season have aired.
 * @returns The held numbers up to `aired`: never more than `aired`.
 */
function countedAmong(numbers: readonly number[], aired: number): number {
  return numbers.filter((one) => one <= aired).length;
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
 * And an owned number ABOVE what aired is not counted — a season of which ten
 * have aired cannot be eleven-tenths complete.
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
      const own = aired === null ? numbers.length : countedAmong(numbers, aired);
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
 * @param rows The season rows (`seasonsHeld` or `completenessHeld`).
 * @returns What is held among what aired, what aired, and the first over the second as a percentage (null with
 *     nothing aired). Never above 100, BY CONSTRUCTION and not by a clamp: a season's counted figure never exceeds its aired
 *     count, and `one-figure-per-media.test.ts` pins it.
 */
export function seasonTally(rows: readonly [number, number | null, number][]): {
  owned: number;
  aired: number;
  percent: number | null;
} {
  const dated = rows.filter((row) => row[1] !== null);
  const counted = dated.length > 0 ? dated : rows;
  const owned = counted.reduce((accumulator, element) => accumulator + element[2], 0);
  const aired = dated.reduce((accumulator, element) => accumulator + (element[1] ?? 0), 0);
  return { owned, aired, percent: aired ? Math.round((owned / aired) * 100) : null };
}

/**
 * The held episodes a medium's figures do NOT count, and say apart (row 754, § 13).
 *
 * A held episode is outside the count when its season has no aired count (no dated episode, or a season the catalogue
 * does not list) or when it lies beyond what aired of its season. They are counted here and drawn on their own line;
 * they are never added to « Possédés ». A medium with no season dated anywhere has no count to be outside of, so
 * nothing is apart.
 *
 * A SEASON ROW NEVER CLAIMS A CAUSE IT CANNOT KNOW. Three cases, no more: a season the catalogue does not list says
 * « hors catalogue » (the seasons read serves it, `offCatalogueBySeason`); a season with no aired count says « sans date
 * de diffusion » — certain, none of its episodes is dated; a season with an aired count and held numbers beyond it says
 * « non comptés », because the server serves a COUNT of the aired episodes and not which ones (P10 serves the tally per
 * season and removes this case): such an episode may be undated, announced, or aired and simply not among the first.
 *
 * @param held What the seasons read answered.
 * @returns `total`: every held episode outside the count. `undated`: for a season with no aired count, how many of its
 *     held episodes are catalogued (not « hors catalogue »). `uncounted`: for a season with an aired count, how many of
 *     its held episodes lie beyond it and are not past the catalogue. Both keyed by season number; a season with none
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
    const apart = numbers.length - (aired === null ? 0 : countedAmong(numbers, aired));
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
 * season's held numbers above its catalogue, and both season rows — the media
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
 * THE CACHE IS KEYED BY THE TITLE a surface holds the follow under; the READ
 * is addressed by the follow's own key (K3-G1), crossed at the door.
 *
 * @param title The follow, as the surface holds it.
 * @returns The query's key and function.
 */
export function completenessQuery(title: string) {
  return {
    queryKey: ["/api/v1/acquisition/followed", title, "completeness"] as const,
    queryFn: async (): Promise<FollowCompleteness> => {
      const key = await followKeyOfTitle(title);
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
