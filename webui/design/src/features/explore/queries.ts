// What the exploration pages ask the server for.
//
// THE LIBRARY'S AND THE FOLLOWS' FACTS ARE IN THE LISTS SERVED, so each is read again at every opening: they move with
// no event of the provider's.
import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";

import type { Schemas } from "../../lib/contract-schemas";
import { PEOPLE_KEY, STUDIOS_KEY } from "../../lib/query-keys";
import { RULES_ADDRESS } from "../../lib/follow-rules";
import { read } from "../../lib/query-client";
import type { FollowEstimate, Job, Kind, Person, PersonTitles, Studio, StudioTitles } from "./types";

/** A person's sections: the dated past, what is to come, what has no date, and the two folded at the bottom. */
export type Section = "released" | "upcoming" | "undated" | "self" | "minor";

const PEOPLE = PEOPLE_KEY[0];
const STUDIOS = STUDIOS_KEY[0];

/**
 * The page after one, or none.
 *
 * @param last The page read.
 * @returns The next page's number.
 */
export const pageAfter = (last: { page: number; pageCount: number }): number | undefined =>
  (last.page < last.pageCount ? last.page + 1 : undefined);

/**
 * A person's head.
 *
 * @param id The person.
 * @returns The query.
 */
export const personQuery = (id: string) => queryOptions({
  queryKey: [...PEOPLE_KEY, id] as const,
  queryFn: () => read<Person>(`${PEOPLE}/${id}`),
  refetchOnMount: "always",
});

/** Which of a person's titles are asked. */
export type PersonAsked = { id: string; kind: Kind; job: Job | null; section: Section };

/**
 * One section of a person's titles, page by page.
 *
 * @param asked Who, which kind, which job and which section.
 * @returns The query.
 */
export const personTitlesQuery = ({ id, kind, job, section }: PersonAsked) => infiniteQueryOptions({
  queryKey: [...PEOPLE_KEY, id, "titles", kind, job, section] as const,
  queryFn: ({ pageParam }) => read<PersonTitles>(`${PEOPLE}/${id}/titles`, new URLSearchParams({
    kind, section, page: String(pageParam), ...(job === null ? {} : { job }),
  })),
  initialPageParam: 1,
  getNextPageParam: pageAfter,
});

/** A studio, or a network: two lists, never one name for both. */
export type StudioOf = "studio" | "network";

/**
 * A studio's head.
 *
 * @param id The studio.
 * @param of Which it is.
 * @returns The query.
 */
export const studioQuery = (id: string, of: StudioOf) => queryOptions({
  queryKey: [...STUDIOS_KEY, id, of] as const,
  queryFn: () => read<Studio>(`${STUDIOS}/${id}`, new URLSearchParams({ of })),
  refetchOnMount: "always",
});

/** Which of a studio's titles are asked. */
export type StudioAsked = { id: string; of: StudioOf; kind: Kind; section: Section; all: boolean; year: number | null };

/**
 * One section of a studio's titles, page by page.
 *
 * @param asked The studio, the kind, the section, and how wide and which year.
 * @returns The query.
 */
export const studioTitlesQuery = ({ id, of, kind, section, all, year }: StudioAsked) => infiniteQueryOptions({
  queryKey: [...STUDIOS_KEY, id, "titles", of, kind, section, all, year] as const,
  queryFn: ({ pageParam }) => read<StudioTitles>(`${STUDIOS}/${id}/titles`, new URLSearchParams({
    of, kind, section, page: String(pageParam), ...(all ? { all: "true" } : {}), ...(year === null ? {} : { year: String(year) }),
  })),
  initialPageParam: 1,
  getNextPageParam: pageAfter,
});

/** The operation that says what some follows would ask for. */
export const ESTIMATE_ADDRESS = "/api/v1/acquisition/followed/estimate";

/**
 * What following some titles would ask for: the seasons already out, and about what they weigh.
 *
 * @param keys The titles, as `<kind>:tmdb:<id>`.
 * @returns The answer.
 */
export const readEstimate = (keys: readonly string[]) =>
  read<FollowEstimate>(ESTIMATE_ADDRESS, new URLSearchParams(keys.map((key): [string, string] => ["medium", key])));

/**
 * The same, for a selection still being made.
 *
 * @param keys The titles taken.
 * @returns The query.
 */
export const estimateQuery = (keys: readonly string[]) => queryOptions({
  queryKey: [ESTIMATE_ADDRESS, ...keys] as const,
  queryFn: () => readEstimate(keys),
});

/**
 * A saga's titles: the rules' own preview of a collection, which holds them and where each stands.
 *
 * @param value The collection.
 * @returns The query.
 */
export const sagaQuery = (value: string) => queryOptions({
  queryKey: [`${RULES_ADDRESS}/preview`, "collection", value, "movie", null] as const,
  queryFn: () => read<Schemas["RulePreview"]>(`${RULES_ADDRESS}/preview`,
    new URLSearchParams({ criterion: "collection", value, kinds: "movie" })),
  refetchOnMount: "always",
});
