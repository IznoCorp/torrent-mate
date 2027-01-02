// What « Lecture » reads. Every read is refreshed by the events of `live.ts`; nothing here asks on a timer.
import { infiniteQueryOptions, keepPreviousData, queryOptions } from "@tanstack/react-query";
import type { Schemas } from "../../lib/contract-schemas";
import { epochOfDay, today } from "../../lib/clock";
import { read } from "../../lib/query-client";
import { MEDIUM_VIEWINGS_KEY, PLAYBACK_NOW_KEY, REMOTE_KEY, VIEWINGS_KEY } from "../../lib/query-keys";

/** The history's page. */
export const PAGE_SIZE = 50;
/** How many rows « En cours » recalls when nothing plays. */
export const LATEST = 3;
/** How many viewings are read for them: an evening of one show is one row, which three viewings cut short. */
const LATEST_READ = 50;

const DAY = 86_400;
const HALF_DAY = DAY / 2;

/** What plays now. */
export type Now = { heardAt?: number | null; plex: "heard" | "away"; playbacks: Schemas["Playback"][] };
/** A page of the history. */
export type Page = { total: number; viewings: Schemas["Viewing"][] };
/** What the filters may offer. */
export type Choices = { people: Schemas["Person"][]; devices: Schemas["PlaybackDevice"][]; since?: number | null };

/** The history's filters, as the store holds them: empty for « all ». */
export type Filters = { person: string; period: string; kind: string; device: string; q: string };

/**
 * The filters in force.
 *
 * @param state The interface's state.
 * @returns Them.
 */
export function filtersOf(state: Record<string, unknown>): Filters {
  const of = (name: string) => String(state[name] ?? "");
  return { person: of("playPerson"), period: of("playPeriod"), kind: of("playKind"), device: of("playDevice"), q: of("playQuery") };
}

/** The parameters the filters ask the server with. */
function asked(filters: Filters, offset: number): URLSearchParams {
  const query = new URLSearchParams();
  if (filters.person) query.set("person", filters.person);
  if (filters.kind) query.set("kind", filters.kind);
  if (filters.device) query.set("device", filters.device);
  if (filters.q.trim()) query.set("q", filters.q.trim());
  // MIDNIGHT OF THE DAY the period starts on, so the answer stands all day and the key does not move by the second.
  if (filters.period) query.set("from", String(epochOfDay(today()) - HALF_DAY - Number(filters.period) * DAY));
  query.set("limit", String(PAGE_SIZE));
  query.set("offset", String(offset));
  return query;
}

/** What plays now. */
export const playbacksQuery = queryOptions({
  queryKey: PLAYBACK_NOW_KEY,
  queryFn: () => read<Now>(PLAYBACK_NOW_KEY[0]),
});

/** What the remote may command, and what is on each. */
export const remoteDevicesQuery = queryOptions({
  queryKey: REMOTE_KEY,
  queryFn: () => read<{ devices: Schemas["RemoteDevice"][] }>(REMOTE_KEY[0]),
});

/** The history, page by page. */
export const viewingsQuery = (filters: Filters) => infiniteQueryOptions({
  queryKey: [...VIEWINGS_KEY, "list", filters] as const,
  queryFn: ({ pageParam }) => read<Page>(VIEWINGS_KEY[0], asked(filters, pageParam)),
  initialPageParam: 0,
  getNextPageParam: (last: Page, pages: Page[]) => {
    const held = pages.reduce((all, page) => all + page.viewings.length, 0);
    return last.viewings.length === 0 || held >= last.total ? undefined : held;
  },
  // THE FORMER LIST STAYS while a filter's answer is out, rather than a blank one.
  placeholderData: keepPreviousData,
});

/** The latest viewings, for an « En cours » where nothing plays. */
export const latestQuery = queryOptions({
  queryKey: [...VIEWINGS_KEY, "latest"] as const,
  queryFn: () => read<Page>(VIEWINGS_KEY[0], new URLSearchParams({ limit: String(LATEST_READ) })),
});

/**
 * What one person watched of one film or show, asked by its ids. A medium no longer known asks nothing: a title is
 * never asked in its place.
 */
export const sameMediumQuery = (person: number, medium: Schemas["MediaRef"] | null | undefined,
  kind: Schemas["Viewing"]["played"]["kind"]) => queryOptions({
  queryKey: [...VIEWINGS_KEY, "same", person, kind, medium?.provider, medium?.providerId] as const,
  queryFn: () => read<Page>(VIEWINGS_KEY[0], new URLSearchParams({
    person: String(person), kind, provider: medium?.provider ?? "", providerId: medium?.providerId ?? "",
    limit: String(PAGE_SIZE),
  })),
  enabled: Boolean(medium),
});

/** What the filters may offer. */
export const choicesQuery = queryOptions({
  queryKey: [...VIEWINGS_KEY, "choices"] as const,
  queryFn: () => read<Choices>("/api/v1/playback/viewings/choices"),
});

/** Who saw a medium. */
export const viewersQuery = (provider: string, id: string, kind: "movie" | "show") => queryOptions({
  queryKey: [...MEDIUM_VIEWINGS_KEY, provider, id, kind] as const,
  queryFn: () => read<{ people: Schemas["MediumPerson"][]; episodes?: number | null }>(
    `/api/v1/media/${provider}/${encodeURIComponent(id)}/viewings`, new URLSearchParams({ kind })),
});
