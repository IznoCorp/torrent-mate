// A follow's completeness, season by season (L24, NE-DOIT-PAS-1).
//
// DERIVED FROM THE SAME SEASONS the seasons read answers — never a second set
// of figures: what aired and what is held, per season, for the medium the
// follow names. A follow whose seasons nobody catalogued answers
// `source: unknown` and no season, never a fabricated all-missing grid.
import { DELETE, GET, POST, route } from "./shared";
import { mockState } from "../state";
import { followForKey, keyOfMedium } from "../follow-key";
import { refused, type MockRoute } from "../router";
import { seasonsAnswerFor } from "./media";
import type { components } from "../../contract/types";

type SeasonCompleteness = components["schemas"]["SeasonCompleteness"];

/** The seasons posed unverified, per follow title, per state of the layer — renewed by a reset. */
const unverified = new WeakMap<object, Map<string, number>>();

/**
 * Poses a follow's seasons from one on as held nowhere and not yet verified in Plex, until the layer is next reset.
 *
 * A DERIVATION, never read: the backend serves each episode's state from the verification it holds
 * (`app/acquisition/states.py`); this only poses the answer it would give for a season no check has reached (row 611).
 *
 * @param title The follow's title.
 * @param fromSeason The first season, 1-based, whose episodes no check has reached.
 */
export function poseUnverifiedSeasons(title: string, fromSeason: number): void {
  const owner = mockState();
  const held = unverified.get(owner) ?? new Map<string, number>();
  held.set(title, fromSeason);
  unverified.set(owner, held);
}

/**
 * How many episodes a follow still holds once its posed seasons are held nowhere: what the follow's own count says.
 *
 * @param title The follow's title.
 * @returns The count of the seasons before the posed one, or undefined when none is posed for it.
 */
export function ownedBeforeUnverified(title: string): number | undefined {
  const from = unverified.get(mockState())?.get(title);
  const follow = mockState().follows.find((one) => one.title === title);
  if (from === undefined || follow === undefined) return undefined;
  const held = seasonsAnswerFor(follow.title, follow.ids as Record<string, unknown> | undefined);
  return Object.entries(held.owned)
    .filter(([season]) => Number(season) < from)
    .reduce((sum, [, episodes]) => sum + new Set(episodes).size, 0);
}

/** The episodes posed grabbed on a torrent kept for seeding only, per follow title, per state of the layer. */
const keptEpisodes = new WeakMap<object, Map<string, [number, number]>>();

/**
 * Poses one episode of a follow grabbed on a torrent its triage keeps for seeding only (row 866), until the next reset.
 *
 * A DERIVATION, never read: the backend serves `kept` off the client's own triage (`app/acquisition/completeness.py`).
 *
 * @param title The follow's title.
 * @param season The episode's season.
 * @param episode Its number.
 */
export function poseKeptEpisode(title: string, season: number, episode: number): void {
  const owner = mockState();
  const posed = keptEpisodes.get(owner) ?? new Map<string, [number, number]>();
  posed.set(title, [season, episode]);
  keptEpisodes.set(owner, posed);
}

/** The episodes a person stopped waiting for, per follow title, per state of the layer: `season|episode`, or `season|*`. */
const setAsideMarks = new WeakMap<object, Map<string, Set<string>>>();

/** The mark of a whole season. */
const WHOLE = "*";

/**
 * The marks one follow holds, created on first write.
 *
 * @param title The follow's title.
 * @returns Its marks.
 */
function marksOf(title: string): Set<string> {
  const owner = mockState();
  const held = setAsideMarks.get(owner) ?? new Map<string, Set<string>>();
  setAsideMarks.set(owner, held);
  const marks = held.get(title) ?? new Set<string>();
  held.set(title, marks);
  return marks;
}

/**
 * Whether one episode of a follow is set aside, by its own mark or its season's.
 *
 * @param title The follow's title.
 * @param season The episode's season.
 * @param episode Its number.
 * @returns True when a mark covers it.
 */
function isSetAside(title: string, season: number, episode: number): boolean {
  const marks = setAsideMarks.get(mockState())?.get(title);
  return marks !== undefined && (marks.has(`${season}|${episode}`) || marks.has(`${season}|${WHOLE}`));
}

/** The status of an act asked of a film: only a show has episodes to set aside. */
const BAD_REQUEST = 400;

/**
 * `setEpisodeAside` and `resumeSeason`: the mark written, or the season's marks forgotten; the follow read back.
 *
 * @param followedId The follow's key.
 * @param season The season, as the path carries it.
 * @param episode The episode to set aside, null for the whole season; undefined to take the season's marks back.
 * @returns The follow, or a refusal.
 */
function markSeason(followedId: string, season: string, episode: number | null | undefined): unknown {
  const follow = followForKey(followedId);
  if (follow === undefined) return refused(NOT_FOUND, "no follow answers to that key", "acquisition.not_found");
  if (follow.kind === "movie") return refused(BAD_REQUEST, "only a followed show has episodes to set aside", "request.invalid", { fields: ["kind"] });
  const marks = marksOf(follow.title);
  if (episode === undefined) {
    for (const mark of [...marks]) if (mark.startsWith(`${season}|`)) marks.delete(mark);
  } else {
    marks.add(`${season}|${episode ?? WHOLE}`);
  }
  return follow;
}

/** The status of a completeness asked of a follow nobody holds. */
const NOT_FOUND = 404;

/** An episode's state in the matrix, as the contract names it. */
const IN_LIBRARY = "in_library";
const TO_GRAB = "to_grab";
const ACQUIRING = "acquiring";

/**
 * The completeness of one follow.
 *
 * @param followedId The follow's key, `<provider>:<providerId>`.
 * @returns The matrix, or a refusal when no follow carries that name.
 */
function completenessOf(followedId: string): unknown {
  const follow = followForKey(followedId);
  if (follow === undefined) return refused(NOT_FOUND, "no follow answers to that key", "acquisition.not_found");
  const held = seasonsAnswerFor(follow.title, follow.ids as Record<string, unknown> | undefined);
  const catalogue = held.seasons as { number?: number; season?: number; episodes?: number | null }[];
  const from = unverified.get(mockState())?.get(follow.title);
  const kept = keptEpisodes.get(mockState())?.get(follow.title);
  const seasons: SeasonCompleteness[] = catalogue.map((entry) => {
    const season = Number(entry.number ?? entry.season);
    const total = held.aired[String(season)] ?? entry.episodes ?? 0;
    // A SEASON THE LIBRARY HOLDS NOTHING OF, posed: no episode of it is owned, none was checked yet.
    const posed = from !== undefined && season >= from;
    const owned = posed ? [] : [...new Set(held.owned[String(season)] ?? [])].filter((episode) => episode <= total);
    // SET ASIDE BY HAND, and not held: what « Reprendre » takes back.
    const aside = (episode: number) => !owned.includes(episode) && isSetAside(follow.title, season, episode);
    const asideCount = Array.from({ length: total }, (_, index) => index + 1).filter(aside).length;
    return {
      season,
      total,
      owned: owned.length,
      queued: 0,
      announced: Math.max((entry.episodes ?? total) - total, 0),
      ...(asideCount > 0 ? { setAside: asideCount } : {}),
      episodes: Array.from({ length: total }, (_, index) => kept?.[0] === season && kept[1] === index + 1
        ? { episode: index + 1, state: ACQUIRING, kept: true, ...(aside(index + 1) ? { setAside: true } : {}) }
        : {
          episode: index + 1,
          state: owned.includes(index + 1) ? IN_LIBRARY : posed ? "unverified" : TO_GRAB,
          ...(aside(index + 1) ? { setAside: true } : {}),
        }),
    };
  });
  return {
    followedId: keyOfMedium(follow),
    title: follow.title,
    kind: follow.kind,
    seasons,
    source: seasons.length > 0 ? "cache" : "unknown",
    providerCatalogEmpty: seasons.length === 0,
    catalogRefreshedAt: null,
  };
}

/** Every route this subject answers. */
export function completenessRoutes(): MockRoute[] {
  return [
    route("readFollowCompleteness", GET, "/acquisition/followed/{followedId}/completeness", (request) =>
      completenessOf(request.parameters.followedId),
    ),
    // « NE PLUS ATTENDRE CET ÉPISODE »: the mark is kept in the layer's state, and the completeness reads it.
    route("setEpisodeAside", POST, "/acquisition/followed/{followedId}/seasons/{season}/set-aside", (request) =>
      markSeason(request.parameters.followedId, request.parameters.season,
        (request.body as { episode?: number | null } | undefined)?.episode ?? null),
    ),
    // « REPRENDRE »: the season's marks are forgotten.
    route("resumeSeason", DELETE, "/acquisition/followed/{followedId}/seasons/{season}/set-aside", (request) =>
      markSeason(request.parameters.followedId, request.parameters.season, undefined),
    ),
  ];
}
