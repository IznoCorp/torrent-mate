// One title, and what we hold of it.
import HOMONYMS_BY_IDENTIFIER from "../seeds/by-identifier-homonyms.json" with { type: "json" };
import CAST_PORTRAITS from "../seeds/cast-portraits.json" with { type: "json" };
import HERO_IMAGES from "../seeds/hero-images.json" with { type: "json" };
import OWNED_EPISODES from "../seeds/owned-episodes.json" with { type: "json" };
import { shelvedEpisodes } from "./season-recovery.ts";
import POSTERS from "../seeds/posters.json" with { type: "json" };
import POSTERS_HIGH_DEFINITION from "../seeds/posters-high-definition.json" with { type: "json" };
import SEASONS from "../seeds/seasons.json" with { type: "json" };
import MEDIA_SHEETS from "../seeds/media-sheets.json" with { type: "json" };
import SEARCH_RESULTS from "../seeds/search-results.json" with { type: "json" };
import TRAILERS from "../seeds/trailers.json" with { type: "json" };
import { mockState } from "../state.ts";
import { scenario } from "../scenario.ts";
import { GET, POST, route } from "./shared.ts";
import { refused, type MockRequest, type MockRoute } from "../router.ts";

// The pipeline is BUSY unless it is idle, and an ask that arrives then is
// queued VISIBLY rather than refused (DOIT-4). It is the contract's own
// `PipelineState` token, carried like every other token in this layer.
const IDLE = "idle";

type Sheets = Record<string, Record<string, unknown>>;
type ByTitle = Record<string, unknown>;

/**
 * Finds EVERY title one provider identity names.
 *
 * ONE IDENTITY NAMES MORE THAN ONE KEY, and returning the first was a defect.
 * The sheets are keyed by title and carry their provider identifiers inside —
 * the fixture's own arrangement — and twenty identities are carried by two keys
 * at once: `Silo (2023)` and `Silo` hold the same three identifiers. The other
 * families are keyed by only ONE of the two, and never the same one: the
 * seasons and the holdings of Silo, Furious and President Curtis are under the
 * bare form while the sheets answer with the dated one. Taking the first match
 * returned nine empty season lists for the three shows a reader opens first.
 *
 * So every match is returned, and each composition below takes the first key
 * the family it is reading actually holds. The demand register asks the backend
 * for a sheet reachable by identity — `/media/:provider/:id` is the address the
 * constitution's DOIT-11 gives it — which removes the question entirely.
 *
 * A FILM AND A SHOW CAN SHARE ONE NUMBER (row 533, D14): the optional `kind` the
 * request names is then the only kind answered, as the server's is.
 *
 * @param provider The provider, `tmdb`, `tvdb` or `imdb`.
 * @param identifier The identifier at that provider.
 * @param kind `movie` or `show` when the request names one.
 * @returns Every title carrying that identity, in the fixture's own order.
 */
function titlesFor(provider: string, identifier: string, kind?: string | null): string[] {
  const found: string[] = [];
  for (const [title, sheet] of Object.entries({ ...(MEDIA_SHEETS as Sheets), ...(mockState().inventedSheets as Sheets) })) {
    const identifiers = sheet.ids as Record<string, unknown> | undefined;
    if (kind && sheet.kind !== kind) continue;
    if (identifiers && String(identifiers[provider] ?? "") === identifier) {
      found.push(title);
    }
  }
  return found;
}

/**
 * The kind a request names, or null: only the two the contract declares are kinds.
 *
 * @param request The request.
 * @returns `movie`, `show`, or null when the address carries none.
 */
function kindOf(request: MockRequest): string | null {
  const kind = request.query.get("kind");
  return kind === "movie" || kind === "show" ? kind : null;
}

/**
 * Reads one family keyed by title, under whichever of the titles it holds.
 *
 * @param family The family, keyed by title.
 * @param titles Every title the identity names.
 * @returns The value, or undefined when no title answers.
 */
function underAnyTitle(family: ByTitle, titles: string[]): unknown {
  for (const title of titles) {
    if (Object.hasOwn(family, title)) return family[title];
  }
  return undefined;
}

/**
 * Picks the portraits of one sheet's own cast out of the global map.
 *
 * @param cast The sheet's cast list.
 * @returns The portraits, keyed by the name each belongs to.
 */
function portraitsFor(cast: unknown): Record<string, string> {
  const portraits = CAST_PORTRAITS as Record<string, string>;
  const found: Record<string, string> = {};
  if (!Array.isArray(cast)) return found;
  for (const member of cast) {
    const name = (member as { name?: unknown }).name;
    if (typeof name === "string" && Object.hasOwn(portraits, name)) {
      found[name] = portraits[name];
    }
  }
  return found;
}

/** One member of a sheet's cast, as the seeds write one. */
type CastMember = { name: string; role?: string };

/** The media posed with a long cast, per state of the layer — renewed by a reset like the rest of its state. */
const longCasts = new WeakMap<object, Set<string>>();

// How many members a posed long cast holds: more than one row of any desktop column.
const LONG_CAST = 14;

/**
 * Poses one medium's sheet with a long cast, until the layer is next reset.
 *
 * A DERIVATION, never read: the server serves the provider's cast, often a dozen names and more, and no seeded sheet
 * holds over six. Posed so a cast longer than its row can be drawn (row 786 j).
 *
 * @param title The medium's title, as a seed spells it.
 */
export function poseLongCast(title: string): void {
  const owner = mockState();
  longCasts.set(owner, new Set([...(longCasts.get(owner) ?? []), title]));
}

/**
 * A sheet's cast as the layer answers it: the seed's, or lengthened where the medium was posed so.
 *
 * THE NAMES ADDED ARE THE OTHER SEEDED SHEETS' OWN, each once: a name the portraits family may hold, never one
 * invented here.
 *
 * @param cast The sheet's seeded cast.
 * @param titles Every title the identity names.
 * @returns The cast to answer.
 */
function castAsPosed(cast: unknown, titles: string[]): unknown {
  const posed = longCasts.get(mockState());
  if (posed === undefined || !titles.some((title) => posed.has(title)) || !Array.isArray(cast)) return cast;
  const named = new Map<string, CastMember>((cast as CastMember[]).map((member) => [member.name, member]));
  for (const other of Object.values(MEDIA_SHEETS as Sheets)) {
    for (const member of (other.cast ?? []) as CastMember[]) {
      if (named.size >= LONG_CAST) return [...named.values()];
      if (!named.has(member.name)) named.set(member.name, member);
    }
  }
  return [...named.values()];
}

/** What a provider's list says of a medium: a resolution candidate or a search result. */
type Listed = {
  title: string; kind: string; year: unknown; overview?: string | null; poster?: string | null; ids: Record<string, unknown>;
};

/**
 * The sheet of a medium known by a provider's list alone: what the list says, and everything else unknown.
 *
 * @param listed What the list says of it.
 * @returns The composed sheet.
 */
function listedSheet(listed: Listed): Record<string, unknown> {
  return {
    title: listed.title,
    kind: listed.kind,
    year: yearOf(listed.year),
    rating: null,
    genres: [],
    runtime: null,
    overview: listed.overview ?? null,
    director: null,
    creator: null,
    cast: [],
    trailer: null,
    ids: listed.ids,
    status: null,
    owned: false,
    poster: listed.poster ?? null,
    posterHighDefinition: null,
    hero: null,
    trailerVideo: null,
    castPortraits: {},
    metadataRefreshedAt: null,
  };
}

/**
 * The sheet of a medium no sheet is seeded for, by its identity: a resolution candidate's, or a search result's.
 *
 * TWO MEDIA CAN SHARE A TITLE — « The Clone Wars » is a film and a series — and the sheets are seeded by title, so one
 * of the two has none: the search that lists it is what is known of it.
 *
 * @param provider The provider, `tmdb`, `tvdb` or `imdb`.
 * @param identifier The identifier at that provider.
 * @param kind `movie` or `show` when the request names one.
 * @returns The composed sheet, or null when no list carries the identity.
 */
export function composedSheet(provider: string, identifier: string, kind?: string | null): unknown {
  const candidate = candidateSheet(provider, identifier, kind);
  if (candidate !== null) return candidate;
  const listed = ([...SEARCH_RESULTS.results, ...HOMONYMS_BY_IDENTIFIER] as Listed[]).find((one) =>
    (!kind || one.kind === kind) && String(one.ids?.[provider] ?? "") === identifier);
  return listed === undefined ? null : listedSheet(listed);
}

/**
 * The sheet of a medium the library does not hold, composed from a resolution
 * candidate carrying that identity (B-578).
 *
 * A candidate's poster opens its sheet, as every poster of the app does, and
 * the provider answers a sheet for ANY identifier — the demand register asks
 * the backend for exactly that. What the candidate carries is what the sheet
 * says: its title, year, synopsis and poster; everything else is unknown, and
 * said as unknown rather than invented. It is not owned.
 *
 * @param provider The provider, `tmdb`, `tvdb` or `imdb`.
 * @param identifier The identifier at that provider.
 * @param kind `movie` or `show` when the request names one: a candidate of the other kind is not it.
 * @returns The composed sheet, or null when no candidate carries the identity.
 */
export function candidateSheet(provider: string, identifier: string, kind?: string | null): unknown {
  for (const decision of mockState().pendingDecisions) {
    if (kind && decision.kind !== kind) continue;
    const candidate = decision.candidates.find(
      (one) => one.provider === provider && String(one.id) === identifier);
    if (candidate === undefined) continue;
    return listedSheet({
      title: candidate.title, kind: decision.kind, year: candidate.year, overview: candidate.overview,
      poster: candidate.poster, ids: { [provider]: candidate.id },
    });
  }
  return null;
}

/**
 * What the layer knows of the medium one identity names: its title, year,
 * poster and whole identity.
 *
 * THE FOLLOW'S CREATE READS THIS (B-673), as a backend fetches a followed
 * medium from its provider by identity. The create joined only the search
 * results and the suggestions, by TITLE, so a series followed from « Incomplets »
 * or from a library sheet was recorded with no poster and no year. The sheets
 * answer first — every library medium has one — then a resolution candidate.
 *
 * @param ids The identity the create carries.
 * @returns What is known, or null when no family holds that identity.
 */
export function knownMedium(
  ids: Record<string, unknown>,
): { title: string; year: string; poster: string | null; ids: Record<string, unknown> } | null {
  for (const [provider, value] of Object.entries(ids)) {
    if (value == null) continue;
    const identifier = String(value);
    const titles = titlesFor(provider, identifier);
    const found = underAnyTitle(MEDIA_SHEETS as ByTitle, titles) as Record<string, unknown> | undefined;
    const known = found === undefined
      ? candidateSheet(provider, identifier) as Record<string, unknown> | null
      : { ...found, title: titles[0], poster: underAnyTitle(POSTERS as ByTitle, titles) ?? null };
    if (known === null) continue;
    return {
      title: String(known.title),
      year: String(known.year ?? ""),
      poster: (known.poster as string | null | undefined) ?? null,
      ids: (known.ids as Record<string, unknown> | undefined) ?? {},
    };
  }
  return null;
}

/**
 * The year a sheet answers: a number, or null when nobody knows it.
 *
 * THE SEEDS WRITE IT AS TEXT, as the fixture they were taken from does, and the
 * contract's `MediaSheet.year` is an integer like every other year it carries —
 * so the answer converts, and the seeds stay what they were taken from.
 *
 * @param written The year as a seed or a candidate holds it.
 * @returns The year, or null.
 */
function yearOf(written: unknown): number | null {
  if (typeof written === "number") return written;
  return typeof written === "string" && /^\d+$/.test(written) ? Number(written) : null;
}

/**
 * Answers one media sheet, composed from the families that hold it.
 *
 * @param request The request.
 * @returns The sheet, or null when no title answers that identity.
 */
function sheet(request: MockRequest): unknown {
  const kind = kindOf(request);
  const titles = titlesFor(request.parameters.provider, request.parameters.providerId, kind);
  const found = underAnyTitle({ ...(MEDIA_SHEETS as ByTitle), ...(mockState().inventedSheets as ByTitle) }, titles) as
    | Record<string, unknown>
    | undefined;
  if (found === undefined) return composedSheet(request.parameters.provider, request.parameters.providerId, kind);
  // The posters and the wide visual live in families of their own, keyed by the
  // same titles. Composing them here is what the demand register asks the
  // backend to do once, in one payload.
  //
  // THE SYNOPSIS IS NOT AMONG THEM, and it was. `SYNOPSIS` is what the engine
  // puts on a LIBRARY CARD; a media sheet carries its own `ov`. Substituting
  // one for the other answered a different text on 213 of the 259 titles both
  // hold, several of them in English — a re-derivation, which the projection
  // rule forbids for exactly this reason.
  // WHAT A DELETE DID TO THIS MEDIUM. `found` is a seed, and a seed does not
  // know about a mutation; a sheet reopened after a confirmed delete answered
  // « Possédés 24 » and offered to delete it again.
  const deleted = titles.some((title) => mockState().deletedTitles.includes(title));
  const cast = castAsPosed(found.cast, titles);
  return {
    ...found,
    ...(cast === found.cast ? {} : { cast }),
    // A SHOW NEVER CATALOGUED HAS NO EPISODE LIST, and its seasons no date.
    ...(uncatalogued(titles) ? withoutCatalogue(found) : {}),
    // A SEASON THE SEASONS READ SERVES WITH NO AIRED COUNT HAS NO DATED EPISODE IN THE SHEET EITHER (row 754): the server
    // serves `aired: null` only for a season none of whose episodes carries a date, so the posed shape drops them here too.
    ...(titles.some((title) => mockState().heldBeyondCountShows.includes(title)) ? withLaterSeasonsUndated(found) : {}),
    year: yearOf(found.year),
    ...(deleted ? { owned: false } : {}),
    // AND THE CONTRACT'S OWN « UNKNOWN ». `MediaSheetResponse.ownership` is
    // required and NULLABLE — null « when the library database is unavailable »
    // — so the layer has to be able to answer it, or a screen's unknown-ownership
    // branch is unreachable and untestable while the contract says a backend
    // reaches it every time that database is down.
    ...(mockState().libraryDatabaseAvailable ? {} : { owned: null }),
    // WHEN THE METADATA WAS LAST RE-READ, or null. It is what the sheet's
    // « Métadonnées rafraîchies » row draws, and it is the state the re-scrape
    // verb MOVES (B-383): before this field the row printed a fixed date as a
    // fact, in every state, over a sheet that had answered nothing.
    metadataRefreshedAt: refreshedAt(titles),
    poster: underAnyTitle(POSTERS as ByTitle, titles),
    posterHighDefinition: underAnyTitle(POSTERS_HIGH_DEFINITION as ByTitle, titles),
    hero: underAnyTitle(HERO_IMAGES as ByTitle, titles),
    trailerVideo: underAnyTitle(TRAILERS as ByTitle, titles),
    // THIS TITLE's cast, not the whole map. The fixture is a global lookup of
    // 170 portraits; serving it entire on every sheet gave the payload a scope
    // the fixture does not have.
    castPortraits: portraitsFor(cast),
  };
}

/**
 * Whether the harness marked a medium's episode list as not known.
 *
 * @param titles Every title the identity names.
 * @returns Whether one of them is marked.
 */
function uncatalogued(titles: string[]): boolean {
  return titles.some((title) => mockState().uncataloguedShows.includes(title));
}

/**
 * What a sheet says of a show never catalogued, as the server answers it: no
 * episode list, and no first air date on the provider's seasons, whose numbers
 * and counts stay.
 *
 * @param found The sheet's seed.
 * @returns The two fields that differ.
 */
function withoutCatalogue(found: Record<string, unknown>) {
  const seasons = found.seasons as { airDate?: string | null }[] | undefined;
  return { episodes: null, seasons: seasons?.map((season) => ({ ...season, airDate: null })) };
}

/**
 * What a sheet says of a posed show whose every season after the first has no dated episode (the S02-S09 of a show with undated seasons), and
 * whose first season dates only its first ten: no air date on the rest, whose numbers and titles stay.
 *
 * @param found The sheet's seed.
 * @returns The two fields that differ.
 */
function withLaterSeasonsUndated(found: Record<string, unknown>) {
  const seasons = (found.seasons ?? []) as { number: number; airDate?: string | null }[];
  const first = seasons[0]?.number;
  const episodes = (found.episodes ?? {}) as Record<string, { number: number; airDate?: string | null }[]>;
  return {
    seasons: seasons.map((season) => (season.number === first ? season : { ...season, airDate: null })),
    episodes: Object.fromEntries(
      Object.entries(episodes).map(([season, list]) => [
        season,
        // The first season keeps the dates of what aired; the episodes after them carry none, as the later seasons'.
        list.map((episode) =>
          Number(season) === first && episode.number <= FIRST_SEASON_AIRED ? episode : { ...episode, airDate: null }),
      ]),
    ),
  };
}

/**
 * When one medium's metadata was last re-read, under whichever title holds it.
 *
 * @param titles Every title the identity names.
 * @returns The instant, or null when it has not been re-read in this session.
 */
function refreshedAt(titles: string[]): string | null {
  const held = mockState().metadataRefreshedAt;
  for (const title of titles) {
    if (Object.hasOwn(held, title)) return held[title];
  }
  return null;
}

/**
 * How many episodes of each season have AIRED at the layer's frozen clock.
 *
 * DERIVED FROM THE CATALOGUE'S OWN EPISODE DATES, never typed a second time. A
 * « manquant » is an episode that has aired and is not held, so the denominator
 * of a season row is this count and not the catalogue's total, which counts the
 * announced episodes too: « Saison 3 · 6/10 · 4 manquants » on a season of which
 * seven had aired said three episodes were missing that nobody could have. ONE
 * derivation, here, so the sheet and the follow panel cannot answer two numbers.
 *
 * A season the catalogue lists with no episode and no list has aired nothing. A
 * season with a total and no list is UNKNOWN, and says null rather than guessing.
 * A title with no sheet answers the counts its season family carries, which is
 * the catalogue the answer falls back to beside it.
 *
 * @param sheet The sheet under whichever title holds it, if any.
 * @param counted The season family's entries for the same identity, if any.
 * @returns The aired count, keyed by season number.
 */
function airedBySeason(
  sheet: Record<string, unknown> | undefined,
  counted: unknown,
): Record<string, number | null> {
  const aired: Record<string, number | null> = {};
  const today = scenario().now;
  const catalogue = sheet?.seasons as
    | { number: number; episodes?: number | null }[]
    | undefined;
  if (catalogue !== undefined) {
    const episodes = (sheet?.episodes ?? {}) as Record<string, { airDate?: string }[]>;
    for (const season of catalogue) {
      const seasonEpisodes = episodes[String(season.number)];
      if (seasonEpisodes !== undefined) {
        aired[String(season.number)] = seasonEpisodes.filter(
          (episode) => Boolean(episode.airDate) && String(episode.airDate) <= today,
        ).length;
      } else {
        aired[String(season.number)] = season.episodes === 0 ? 0 : null;
      }
    }
    return aired;
  }
  for (const season of (counted ?? []) as { season: number; aired: number }[]) {
    aired[String(season.season)] = season.aired;
  }
  return aired;
}

/**
 * The seasons read's answer for a medium known under these titles.
 *
 * @param titles Every title the medium's identity is held under.
 * @returns The catalogue, the episodes held by season, and what aired by season.
 */
export function seasonsAnswer(titles: string[]) {
  const found = underAnyTitle(MEDIA_SHEETS as ByTitle, titles) as
    | Record<string, unknown>
    | undefined;
  const counted = underAnyTitle(SEASONS as ByTitle, titles);
  // ONE SHAPE AT ONE OPERATION (B-471). The sheet's catalogue is
  // `{number, episodes, airDate}`; the counted family is keyed `{season, aired,
  // owned}` and answered as it was, so a series with no sheet catalogue drew
  // rows whose number was `undefined`. It is answered in the catalogue's names.
  const catalogue = (found?.seasons as { number: number; episodes: number | null }[] | undefined)
    ?? ((counted ?? []) as { season: number; aired: number | null }[])
      .map((one) => ({ number: one.season, episodes: one.aired }));
  // A SEASON SHELVED BY ITS RECOVERY is held whole from then on.
  const owned = { ...(underAnyTitle(OWNED_EPISODES as ByTitle, titles) ?? {}), ...shelvedEpisodes(titles) } as Record<string, number[]>;
  // A SHOW NEVER CATALOGUED lists the seasons held, with nothing known of them.
  if (uncatalogued(titles)) return untallied(heldSeasonsOnly(owned));
  const answer = {
    // Each season says the held numbers its catalogue does not list (BK7).
    seasons: catalogue.map((season) => ({ ...season, offCatalogue: offCatalogue(season, owned) })),
    owned,
    aired: airedBySeason(found, counted),
  };
  const beyond = titles.some((title) => mockState().heldBeyondCountShows.includes(title));
  return withTally(beyond ? heldBeyondCount(answer) : answer, beyond && found ? withLaterSeasonsUndated(found).episodes : found?.episodes);
}

/**
 * The seasons read of a show never catalogued, with the tally fields the server serves it: no tally, no count per
 * season, nothing missing.
 *
 * @param answer The held seasons (`heldSeasonsOnly`).
 * @returns The same read with its tally fields.
 */
function untallied<Answer extends { aired: Record<string, number | null> }>(answer: Answer) {
  return {
    ...answer,
    tally: null,
    heldAired: Object.fromEntries(Object.keys(answer.aired).map((season): [string, number | null] => [season, null])),
    missing: Object.fromEntries(Object.keys(answer.aired).map((season): [string, number[]] => [season, []])),
  };
}

/**
 * The aired episode numbers of one season, at the layer's frozen clock.
 *
 * THE SHEET'S OWN DATES when they account for the season's aired count; a seed that gives a count and no list (or a
 * list whose dates the posed state rewrote) aired its first `aired` episodes. Specials never air.
 *
 * @param season The season number.
 * @param aired The season's aired count, or null.
 * @param episodes The sheet's episodes, keyed by season number, when it has a list.
 * @returns The aired numbers, ascending.
 */
function airedNumbers(season: number, aired: number | null, episodes: unknown): number[] {
  if (aired === null || season === 0) return [];
  const today = scenario().now;
  const list = ((episodes ?? {}) as Record<string, { number: number; airDate?: string | null }[]>)[String(season)] ?? [];
  const dated = list.filter((episode) => Boolean(episode.airDate) && String(episode.airDate) <= today).map((one) => one.number);
  return dated.length === aired ? [...new Set(dated)].sort((left, right) => left - right)
    : Array.from({ length: aired }, (ignored, index) => index + 1);
}

/**
 * The seasons read with the tally the server serves (row 801): per season, the aired episodes held and those missing,
 * and for the show the aired total and the held among it — ONE crossing of the aired numbers with the held ones, the
 * server's `completeness()`, never « held number <= aired count ».
 *
 * @param answer The seasons read without its tally.
 * @param episodes The sheet's episodes, keyed by season number, when it has a list.
 * @returns The same read with `tally`, `heldAired` and `missing`.
 */
function withTally<Answer extends { seasons: { number: number }[]; owned: Record<string, number[]>; aired: Record<string, number | null> }>(
  answer: Answer,
  episodes: unknown,
) {
  const heldAired: Record<string, number | null> = {};
  const missing: Record<string, number[]> = {};
  let aired = 0;
  let owned = 0;
  for (const { number } of answer.seasons) {
    const count = answer.aired[String(number)] ?? null;
    const held = new Set(answer.owned[String(number)] ?? []);
    const numbers = airedNumbers(number, count, episodes);
    const holds = numbers.filter((one) => held.has(one)).length;
    heldAired[String(number)] = count === null ? null : holds;
    missing[String(number)] = numbers.filter((one) => !held.has(one));
    aired += numbers.length;
    owned += holds;
  }
  return { ...answer, tally: { aired, owned }, heldAired, missing };
}

/**
 * The seasons read with held files outside its count, as the server answers one (row 754): every season after the
 * first has no dated episode (its aired count is null), and a held file sits in a season the catalogue lists with no
 * episode — `offCatalogue` names it.
 *
 * @param answer The seasons read as the seeds give it.
 * @returns The same read with the later seasons undated and an unlisted season held.
 */
function heldBeyondCount<Answer extends { seasons: { number: number }[]; owned: Record<string, number[]>; aired: Record<string, number | null> }>(
  answer: Answer,
): Answer {
  const [first] = answer.seasons;
  const aired = Object.fromEntries(Object.entries(answer.aired).map(([season, count]) =>
    [season, Number(season) === first?.number ? FIRST_SEASON_AIRED : null]));
  const firstKey = String(first?.number);
  return {
    ...answer,
    seasons: [...answer.seasons, { number: UNLISTED_SEASON, episodes: 0, airDate: null, offCatalogue: [1] }],
    // The first season also holds one episode beyond what aired of it (the catalogue lists it, no date counts it).
    owned: {
      ...answer.owned,
      [firstKey]: [...new Set([...(answer.owned[firstKey] ?? []), HELD_BEYOND_AIRED])],
      [String(UNLISTED_SEASON)]: [1],
    },
    aired: { ...aired, [String(UNLISTED_SEASON)]: null },
  };
}

/* How many episodes of the posed show's first season have aired: the others of its catalogue carry no date. */
const FIRST_SEASON_AIRED = 10;

/* The held episode of the first season that lies beyond FIRST_SEASON_AIRED: « non compté ». */
const HELD_BEYOND_AIRED = 12;

/* The season a held file sits in that no catalogue lists (a show's unlisted S1988). */
const UNLISTED_SEASON = 1988;

/**
 * The seasons read of a show never catalogued, as the server answers it.
 *
 * @param owned The held numbers, by season.
 * @returns The held seasons: no count, no date, nothing aired known.
 */
function heldSeasonsOnly(owned: Record<string, number[]>) {
  const held = Object.keys(owned)
    .map(Number)
    .filter((number) => owned[String(number)].length > 0)
    .sort((left, right) => left - right);
  return {
    seasons: held.map((number) => ({ number, episodes: null, airDate: null, offCatalogue: [] as number[] })),
    owned,
    aired: Object.fromEntries(held.map((number): [string, number | null] => [String(number), null])),
  };
}

/**
 * The held numbers of one season above what its catalogue lists (BK7).
 *
 * ABOVE THE CATALOGUE'S OWN COUNT, never above what aired: a held episode the
 * catalogue announces and has not aired is listed, so it is not off the
 * catalogue. A season whose catalogue gives no count lists nothing to be above.
 *
 * @param season The catalogue's season: its number and how many episodes it lists.
 * @param owned The held numbers, by season.
 * @returns The held numbers above the catalogue, ascending, each once.
 */
function offCatalogue(season: { number: number; episodes: number | null }, owned: Record<string, number[]>): number[] {
  const total = season.episodes;
  if (total == null) return [];
  return [...new Set(owned[String(season.number)] ?? [])]
    .filter((number) => number > total)
    .sort((left, right) => left - right);
}

/* The two providers an identity is addressed by, in the order the served
   address prefers them. */
const FIRST_PROVIDER = "tvdb";
const FALLBACK_PROVIDER = "tmdb";

/* The layer holds no library folder: every sheet it seeds names its poster by
   URL, so no medium has a folder poster to answer. */
const NOT_FOUND = 404;
const FORBIDDEN = 403;
const OUTSIDE_SANDBOX = "the medium's folders lie outside this sandbox's own roots";
const NO_FOLDER_POSTER = "the layer holds no library folder poster";

/**
 * The seasons read's answer for one title, resolved through its identity as the route resolves it.
 *
 * @param title The title a rule asks about.
 * @param ids Its provider identity, when one is known.
 * @returns The same answer the route gives for that identity.
 */
export function seasonsAnswerFor(title: string, ids: Record<string, unknown> | undefined) {
  const provider = ids?.[FIRST_PROVIDER] ? FIRST_PROVIDER : ids?.[FALLBACK_PROVIDER] ? FALLBACK_PROVIDER : null;
  const titles = provider ? titlesFor(provider, String(ids?.[provider])) : [];
  return seasonsAnswer(titles.length ? titles : [title]);
}

/** Every route this subject answers. */
export function mediaRoutes(): MockRoute[] {
  return [
    route("readMediaSheet", GET, "/media/{provider}/{providerId}", sheet),
    route(
      "readMediaSeasons",
      GET,
      "/media/{provider}/{providerId}/seasons",
      (request) => {
        // A FILM HAS NO SEASONS: asked as one, the address names no show.
        if (kindOf(request) === "movie") return null;
        const titles = titlesFor(
          request.parameters.provider,
          request.parameters.providerId,
          kindOf(request),
        );
        // THE CATALOGUE IS THE SHEET'S OWN, and this answered a different
        // family. `SEASONS` is keyed by title like everything else here, but it
        // is not what the engine crossed: `seasonsOf` read `sheetFor(title)
        // .seasons` — the catalogue carried INSIDE the sheet — and fell back to
        // the owned numbers only when it was empty. Measured on « mediasheet-
        // series »: the sheet carries four seasons and `SEASONS` holds three,
        // so the matrix drew one short. Same class as B-088: two families
        // keyed the same way are not the same answer.
        return seasonsAnswer(titles);
      },
    ),
    route(
      "readMediaPoster",
      GET,
      "/media/{provider}/{providerId}/poster",
      () => refused(NOT_FOUND, NO_FOLDER_POSTER, "media.not_found"),
    ),
    route(
      "rescrapeMedia",
      POST,
      "/media/{provider}/{providerId}/rescrape",
      (request) => {
        const titles = titlesFor(
          request.parameters.provider,
          request.parameters.providerId,
          kindOf(request),
        );
        // A MEDIUM NO IDENTITY NAMES IS NOT RE-SCRAPED, and the layer says so
        // with a 404 rather than an acknowledgement: a handler that answered a
        // success here would be the « said, not done » defect this operation
        // exists to end, wearing the layer's clothes instead of the verb's.
        if (titles.length === 0) return null;
        // A SANDBOX'S GUARD REFUSES A MEDIUM OUTSIDE ITS OWN FOLDERS (row 718): nothing is asked, nothing moves.
        if (mockState().rescrapeOutsideSandbox)
          return refused(FORBIDDEN, OUTSIDE_SANDBOX, "media.outside_sandbox", {
            provider: request.parameters.provider,
            providerId: request.parameters.providerId,
          });
        // THE STATE THE ANSWER IS ABOUT MOVES, and it moves for EVERY title the
        // identity names — the sheets are keyed by title and twenty identities
        // carry two keys each (B-088), so writing under the first would leave
        // the read answering null under the other.
        //
        // THE INSTANT IS THE LAYER'S FROZEN CLOCK, never `Date.now()`: this
        // layer is deterministic by contract, and a stamp drawn from the wall
        // clock would make the same state driven twice answer different bytes
        // and put the oracle out of reach.
        const when = scenario().now;
        for (const title of titles) mockState().metadataRefreshedAt[title] = when;
        return {
          provider: request.parameters.provider,
          providerId: request.parameters.providerId,
          queued: mockState().pipelineState !== IDLE,
          // NULL, ALWAYS. The layer holds no run identifier at all — every
          // other verb here answers the same — and the register asks the
          // backend for one.
          runUid: null,
        };
      },
    ),
  ];
}
