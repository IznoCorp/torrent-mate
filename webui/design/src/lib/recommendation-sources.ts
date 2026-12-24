// How the last suggestions refresh's ask of each recommendation source ended — the ONE fact three screens read
// (row 916).
//
// Trakt refused the key at every call and Découvrir showed an empty deck, Système nothing, Réglages a key
// « définie »: no screen knew. The refresh derives the outcome once, the server stores and serves it, and Découvrir,
// Système and Réglages read it here — none of them guesses it from an empty deck. In `lib/` because three features
// read it and a feature never imports another.
import { useQuery } from "@tanstack/react-query";
import i18next from "i18next";
import { momentOf } from "./clock";
import type { Schemas } from "./contract-schemas";
import { read, sharedQueryClient } from "./query-client";

/** One source's last outcome, as the server serves it. */
export type RecommendationSource = Schemas["RecommendationSource"];

const ADDRESS = "/api/v1/acquisition/recommendation-sources";

/** The read, as a query definition: the deck's imperative feed reads what landed under the same key. */
export const recommendationSourcesQuery = {
  queryKey: [ADDRESS],
  queryFn: async () => read<RecommendationSource[]>(ADDRESS),
};

/**
 * Each source's last outcome, read for a component.
 *
 * @returns The query.
 */
export const useRecommendationSources = () => useQuery(recommendationSourcesQuery);

/**
 * The sources as the cache holds them, for the deck's imperative feed, which no component subscribes for.
 *
 * @returns The sources, or an empty list before the read answered.
 */
export function heldRecommendationSources(): RecommendationSource[] {
  return sharedQueryClient?.getQueryData<RecommendationSource[]>(recommendationSourcesQuery.queryKey) ?? [];
}

/**
 * The source that refuses our key, when one does.
 *
 * @param sources The sources the server served.
 * @returns The first source whose last refresh was refused, or undefined.
 */
export const refusingSource = (sources: readonly RecommendationSource[]): RecommendationSource | undefined =>
  sources.find((source) => source.outcome === "refused");

/**
 * The other sources whose last refresh answered: while one does, the deck still fills (row 924's second source).
 *
 * @param sources The sources the server served.
 * @param failed The source that refused or did not answer.
 * @returns Every other source whose last outcome is `answered`.
 */
export const answeringOthers = (
  sources: readonly RecommendationSource[],
  failed: RecommendationSource,
): RecommendationSource[] => sources.filter((source) => source !== failed && source.outcome === "answered");

/**
 * Whether a source refused or did not answer and no other answered: only then is an empty deck the sources' doing.
 *
 * @param sources The sources the server served.
 * @returns True when a source failed and none answered.
 */
export const sourcesFailedAlone = (sources: readonly RecommendationSource[]): boolean =>
  sources.some((source) => source.outcome === "refused" || source.outcome === "unreachable") &&
  !sources.some((source) => source.outcome === "answered");

/**
 * Several sources' names as one phrase, in the reader's language (« TMDB », « TMDB and X »).
 *
 * @param sources The sources.
 * @returns Their names, joined.
 */
export const sourceNames = (sources: readonly RecommendationSource[]): string =>
  new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(sources.map(sourceName));

/**
 * The instant a source was last asked, in the reader's own local time.
 *
 * @param source The source.
 * @returns The moment, or an empty string when it was never asked.
 */
export const askedAt = (source: RecommendationSource): string => (source.at === null ? "" : momentOf(source.at));

/**
 * A source's name, as Réglages names its provider.
 *
 * @param source The source.
 * @returns The name.
 */
export const sourceName = (source: RecommendationSource): string =>
  i18next.t(`settings.labels.${source.provider}`, { defaultValue: source.provider });
