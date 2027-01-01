// The exploration pages: a person's titles, a studio's or a network's, a saga's, each saying where it stands.
//
// EVERY PERSON, STUDIO AND TITLE IS INVENTED (`seeds/explore.json`): no provider is asked. The identifiers are the
// states a screen draws: 900001 a long filmography, 900002 a short one, 900003 none, 900004 the provider down with a
// list kept, 900005 down with none; 9001 a studio of thousands, 9002 a small one, 9003 down with a list kept, 9004
// empty, 9005 down with none; 9101 a network. An account that may not ask for a title is served the held ones alone.
// A saga's films are the suggestions' own, with their posters and identities: one stable slice of them by its id.
import SUGGESTIONS from "../seeds/suggestions.json" with { type: "json" };
import SEED from "../seeds/explore.json" with { type: "json" };
import type { components } from "../../contract/types";
import { signedInId, signedInRights } from "../identity.ts";
import { refused, type MockRequest, type MockRoute, type Refusal } from "../router.ts";
import { mockState } from "../state.ts";
import { today } from "../../lib/clock.ts";
import { linkedAs } from "./sheet-links.ts";
import { GET, route } from "./shared.ts";

type Schemas = components["schemas"];
type Title = Schemas["ExploreTitle"];
type Job = Schemas["PersonTitles"]["job"];
type Section = Schemas["PersonTitles"]["section"];
type Kind = Title["kind"];
type Counts = Record<Section, number>;
type Person = { name: string; department: string; gender?: "female" | "male"; birthDate: string | null; deathDate: string | null; kept?: boolean; down?: boolean } & Partial<Record<Job, Record<Kind, Counts>>>;
type Company = (typeof SEED.studios)["9001"] & { kept?: boolean; down?: boolean };

const PEOPLE = SEED.people as unknown as Record<string, Person>;
const NOT_FOUND = 404;
const UNAVAILABLE = 503;
const PAGE = 20;
// The most titles a studio's header says the standing of, and the list each kind's titles are numbered in.
const WHOLE_TITLES = 200;
const KIND_LIST = { movie: 0, show: 1 } as const;
const JOBS: readonly Job[] = ["acting", "directing", "writing", "producing"];
const SECTIONS: readonly Section[] = ["released", "upcoming", "undated", "self", "minor"];
// The states titles cycle through, so a list shows every mark.
const STATES: readonly Title["state"][] = ["held", "none", "none", "held", "partial", "none", "unknown"];
const FOLLOWED_EVERY = 5;
const REFUSED_EVERY = 11;
// Where each section's and kind's identifiers start, so no two titles share one.
const ID_BASE = 700000;
// What one film, one episode and one season are taken to weigh, and how many seasons the shows cycle through.
const FILM_BYTES = 6_000_000_000;
const EPISODE_BYTES = 1_200_000_000;
const EPISODES_PER_SEASON = 8;
const SEASON_CYCLE = 4;
const ID_STRIDE = 10000;
const FIRST_YEAR = 2025;
// A saga's films: one in this many of the suggestions, one in this many still to come, and what each weighs.
const SAGA_SLICES = 3;
const SAGA_AHEAD_EVERY = 6;
const SAGA_FILM_BYTES = 9_300_000_000;
// The order the films of one date are served in.
const SAGA_ORDER: readonly Title["state"][] = ["none", "followed", "held"];

const unknownOne = () => refused(NOT_FOUND, "nothing under this id", "media.not_found", { provider: "tmdb" });
const silent = () => refused(UNAVAILABLE, "the provider does not answer", "provider.unavailable", { provider: "tmdb" });
const kept = (down: boolean | undefined) => (down ? { keptFrom: SEED.keptFrom } : {});
const full = () => signedInRights().holds("acquisition.request");
const held = (one: Title) => one.state === "held" || one.state === "partial";

/** How some titles stand, in three groups that never overlap; one in doubt is in none. */
const tallied = (all: Title[]) => ({
  held: all.filter(held).length,
  followed: all.filter((one) => one.followed && !held(one)).length,
  missing: all.filter((one) => one.state === "none").length,
});

/** One invented title, the same at every read for the same place in the same list. */
function title(kind: Kind, section: Section, place: number, list: number, roles: string[]): Title {
  const number = ID_BASE + list * ID_STRIDE + place;
  const upcoming = section === "upcoming";
  const year = section === "undated" ? null : upcoming ? FIRST_YEAR + 2 + Math.floor(place / 4) : FIRST_YEAR - Math.floor(place / 3);
  const month = String(upcoming ? 1 + (place % 12) : 12 - (place % 12)).padStart(2, "0");
  const raw = upcoming ? "none" : STATES[(place + list) % STATES.length];
  const followed = (place + list) % FOLLOWED_EVERY === FOLLOWED_EVERY - 1;
  const owned = kind === "movie" && raw === "partial" ? "held" : raw;
  const state = owned === "none" && followed ? "followed" : owned;
  const absent = state === "none" || state === "followed";
  return {
    kind, tmdbId: number,
    title: `${SEED.words[(place + list) % SEED.words.length]} ${SEED.tails[(place * 3 + list) % SEED.tails.length]}`,
    year, releaseDate: year === null ? null : `${year}-${month}-14`, poster: null, roles,
    group: section === "self" || section === "minor" ? section : "main", upcoming, state, followed,
    ...(signedInRights().holds("acquisition.see.others") ? { followedByOthers: absent && followed } : {}),
    refused: state === "none" && (place + list) % REFUSED_EVERY === REFUSED_EVERY - 1,
    ids: { tmdb: number },
    ...(state === "partial" ? { heldSeasons: 2, totalSeasons: 3 + (place % SEASON_CYCLE) } : {}),
    ...(kind === "movie" && (absent || state === "unknown") ? { estimatedBytes: FILM_BYTES } : {}),
  };
}

/** The titles of one section of one person's job and kind. */
function credits(id: string, job: Job, kind: Kind, section: Section): Title[] {
  const count = PEOPLE[id][job]?.[kind][section] ?? 0;
  const list = Number(id.slice(-1)) * 40 + JOBS.indexOf(job) * 10 + SECTIONS.indexOf(section) * 2 + (kind === "show" ? 1 : 0);
  const all = Array.from({ length: count }, (_, place) => title(kind, section, place, list,
    [job === "acting" ? (section === "self" ? "Self" : SEED.characters[place % SEED.characters.length]) : "Director"]));
  return full() ? all : all.filter(held);
}

/** The jobs of a person that have a title this account is served. */
function jobsOf(id: string): Schemas["PersonJob"][] {
  const count = (job: Job, kind: Kind) => SECTIONS.reduce((sum, section) => sum + credits(id, job, kind, section).length, 0);
  return JOBS.map((job) => ({ job, movies: count(job, "movie"), shows: count(job, "show") }))
    .filter((one) => one.movies + one.shows > 0);
}

const DEPARTMENTS: Record<string, Job> = { Acting: "acting", Directing: "directing", Writing: "writing", Production: "producing" };

/** The job a person's page opens on. */
const defaultJob = (id: string, jobs: Schemas["PersonJob"][]): Job => {
  const known = DEPARTMENTS[PEOPLE[id].department];
  return jobs.find((one) => one.job === known)?.job ?? jobs[0]?.job ?? known;
};

/** The person an address names, or the refusal. */
function person(request: MockRequest): string | Refusal {
  const id = request.parameters.personId;
  if (!(id in PEOPLE)) return unknownOne();
  return PEOPLE[id].down ? silent() : id;
}

/** One page of a list. */
const pageOf = <One>(all: One[], page: number): One[] => all.slice((page - 1) * PAGE, page * PAGE);

/** The studio or network an address names, or the refusal. */
function company(request: MockRequest): { held: Company; of: "studio" | "network" } | Refusal {
  const of = request.query.get("of") === "network" ? "network" : "studio";
  const table = (of === "network" ? SEED.networks : SEED.studios) as unknown as Record<string, Company>;
  const found = table[request.parameters.studioId];
  if (found === undefined) return unknownOne();
  return found.down ? silent() : { held: found, of };
}

/** Whether a studio is small enough for its header to say how its titles stand. */
const whole = (one: Company) => {
  const count = one.movie.everything + one.show.everything;
  return count > 0 && count <= WHOLE_TITLES;
};

/** The films of a saga, each where it stands for the signed-in account. */
function sagaFilms(sagaId: number): Title[] {
  const state = mockState();
  const rejected = state.rejectedSuggestions[signedInId()] ?? [];
  const day = today();
  return SUGGESTIONS.flatMap((one, index): Title[] => {
    const tmdbId = (one.ids as { tmdb?: number }).tmdb;
    if (one.kind !== "movie" || tmdbId === undefined || index % SAGA_SLICES !== sagaId % SAGA_SLICES) return [];
    const known = (each: { ids?: object | null }) => (each.ids as { tmdb?: number } | null)?.tmdb === tmdbId;
    const followed = state.follows.some(known);
    const stands = followed ? "followed" : state.library.some(known) ? "held" : "none";
    const releaseDate = index % SAGA_AHEAD_EVERY === SAGA_AHEAD_EVERY - 1 ? `2027-0${1 + (index % 9)}-14`
      : one.year === null ? null : `${one.year}-05-02`;
    const refusedHere = stands === "none" && rejected.includes(one.id);
    return [{
      kind: "movie", tmdbId, ids: one.ids as Title["ids"], title: one.title, year: one.year, releaseDate, poster: one.poster,
      roles: [], group: "main", upcoming: releaseDate !== null && releaseDate > day, state: stands, followed, refused: refusedHere,
      ...(stands === "none" && !refusedHere ? { estimatedBytes: SAGA_FILM_BYTES } : {}),
    }];
  }).sort((one, other) => Number(one.refused) - Number(other.refused) || SAGA_ORDER.indexOf(one.state) - SAGA_ORDER.indexOf(other.state))
    .sort((one, other) => (other.releaseDate ?? "").localeCompare(one.releaseDate ?? ""));
}

/** Every route this subject answers. */
export function exploreRoutes(): MockRoute[] {
  return [
    route("readPerson", GET, "/people/{personId}", (request) => {
      const id = person(request);
      if (typeof id !== "string") return id;
      const one = PEOPLE[id];
      const jobs = jobsOf(id);
      return {
        id: Number(id), name: linkedAs.get(Number(id)) ?? one.name, portrait: null, birthDate: one.birthDate, ...(one.gender ? { gender: one.gender } : {}),
        deathDate: one.deathDate, defaultJob: defaultJob(id, jobs), jobs, ...kept(one.kept),
        ...(full() ? { totals: tallied(jobs.flatMap((each) => SECTIONS.flatMap((section) =>
          [...credits(id, each.job, "movie", section), ...credits(id, each.job, "show", section)]))) } : {}),
      };
    }),
    route("readPersonTitles", GET, "/people/{personId}/titles", (request) => {
      const id = person(request);
      if (typeof id !== "string") return id;
      const jobs = jobsOf(id);
      const job = (request.query.get("job") as Job | null) ?? defaultJob(id, jobs);
      const counted = jobs.find((one) => one.job === job) ?? { job, movies: 0, shows: 0 };
      const kind = (request.query.get("kind") as Kind | null) ?? (counted.movies === 0 && counted.shows > 0 ? "show" : "movie");
      const section = (request.query.get("section") ?? "released") as Section;
      const page = Number(request.query.get("page") ?? 1);
      const all = credits(id, job, kind, section);
      const length = (one: Section) => credits(id, job, kind, one).length;
      return {
        kind, job, section, items: pageOf(all, page), page, pageCount: Math.ceil(all.length / PAGE), total: all.length,
        sections: {
          released: length("released"), upcoming: length("upcoming"), undated: length("undated"),
          self: length("self"), minor: length("minor"),
        },
        kinds: { movies: counted.movies, shows: counted.shows },
        ...(full() ? { tally: tallied(all) } : {}),
        possessionUnknown: false, ...kept(PEOPLE[id].kept),
      };
    }),
    route("readStudio", GET, "/studios/{studioId}", (request) => {
      const found = company(request);
      if ("status" in found) return found;
      const { held: one, of } = found;
      return {
        id: Number(request.parameters.studioId), of, name: one.name, logo: null, country: one.country,
        headquarters: one.headquarters, parent: one.parent,
        ...(full() ? { movies: one.movie.everything, shows: one.show.everything } : {}), ...kept(one.kept),
        ...(full() && whole(one) ? { totals: tallied((["movie", "show"] as const).flatMap((kind) =>
          Array.from({ length: one[kind].released }, (_, place) => title(kind, "released", place, KIND_LIST[kind], [])))) }
          : {}),
      };
    }),
    route("readStudioTitles", GET, "/studios/{studioId}/titles", (request) => {
      const found = company(request);
      if ("status" in found) return found;
      const kind = (request.query.get("kind") ?? (found.of === "network" ? "show" : "movie")) as Kind;
      const section = (request.query.get("section") ?? "released") as "released" | "upcoming" | "undated";
      const everything = request.query.get("all") === "true";
      const year = request.query.get("year");
      const page = Number(request.query.get("page") ?? 1);
      const counts = found.held[kind];
      const count = section === "released" && everything ? counts.everything - counts.upcoming - counts.undated : counts[section];
      const list = Number(request.parameters.studioId.slice(-1)) * 40 + SECTIONS.indexOf(section) * 2 + (kind === "show" ? 1 : 0);
      const one = (place: number) => title(kind, section, place, list, []);
      let total = Math.max(count, 0);
      let items: Title[];
      if (full() && year === null) {
        items = pageOf(Array.from({ length: total }, (_, place) => place), page).map(one);
      } else {
        const all = Array.from({ length: total }, (_, place) => one(place))
          .filter((each) => (year === null || each.year === Number(year)) && (full() || (section === "released" && held(each))));
        total = all.length;
        items = pageOf(all, page);
      }
      return {
        kind, section, all: everything, year: year === null ? null : Number(year), items, page,
        pageCount: Math.ceil(total / PAGE), total, complete: full() || total === 0 || counts.released <= PAGE * PAGE,
        possessionUnknown: false, ...kept(found.held.kept),
      };
    }),
    route("readSagaTitles", GET, "/sagas/{sagaId}/titles", (request) =>
      ({ items: sagaFilms(Number(request.parameters.sagaId)), possessionUnknown: false })),
  ];
}
