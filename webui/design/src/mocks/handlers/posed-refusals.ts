// Follows whose last search kept nothing, each posed with what the server says refused it (row 857).
//
// THE BACKEND SERVES IT SO. A search that concluded with nothing takeable stores its refusals on the wanted row
// (`acquire/_search_pass.py`, migration 042); the follow serves the latest one of its waiting rows as `searchRefusals`
// (`app/acquisition/follows.py`), with the raw count, the count per cause, the audio the search accepted, and on a show
// the row and the hour. The pose is a DERIVATION, shown as one: it adds the follow, and the layer reads it like any
// other. Every title is invented.
import type { components } from "../../contract/types";
import { mockState } from "../state";

type Follow = components["schemas"]["Follow"];

/** One day, in epoch seconds. */
const DAY = 24 * 3600;

/** When the show's refused search ran, posed: a fixed instant, so its hour reads the same on every run. */
export const REFUSED_SHOW_SEARCHED_AT = 1_766_510_220;

/** The follows the named states pose, by the sentence each says. */
export const REFUSED_FOLLOWS = {
  /** Three releases found, none in French; the search accepted French alone. */
  frenchOnly: {
    id: 9_908_571,
    title: "Quiet Harbour",
    kind: "movie",
    allFiltered: true,
    searchRefusals: { rawCount: 3, causes: [{ cause: "language", count: 3 }], acceptedAudio: ["VF"] },
  },
  /** One release found, neither in French nor with French subtitles; the profile accepted both. */
  frenchOrSubtitles: {
    id: 9_908_572,
    title: "Pale Orchard",
    kind: "movie",
    allFiltered: true,
    searchRefusals: { rawCount: 1, causes: [{ cause: "language", count: 1 }], acceptedAudio: ["VF", "VOSTFR"] },
  },
  /** Two releases found, none in the original version the profile asked for. */
  profileSet: {
    id: 9_908_573,
    title: "Northern Relay",
    kind: "movie",
    allFiltered: true,
    searchRefusals: { rawCount: 2, causes: [{ cause: "language", count: 2 }], acceptedAudio: ["VO"] },
  },
  /** The trackers returned nothing at all. */
  nothingOnTrackers: {
    id: 9_908_574,
    title: "Empty Lantern",
    kind: "movie",
    allFiltered: false,
    searchRefusals: { rawCount: 0, causes: [], acceptedAudio: ["VF"] },
  },
  /** Three releases found, every one of another film: nothing of the wanted film was offered (row 970). */
  otherFilm: {
    id: 9_908_576,
    title: "Cobalt Meadow",
    kind: "movie",
    allFiltered: true,
    searchRefusals: { rawCount: 3, causes: [{ cause: "title", count: 3 }], acceptedAudio: ["VF"] },
  },
  /** Five releases found: three of another film, the two of the wanted film without French audio (row 970). */
  otherFilmAndLanguage: {
    id: 9_908_577,
    title: "Amber Quay",
    kind: "movie",
    allFiltered: true,
    searchRefusals: {
      rawCount: 5,
      causes: [{ cause: "title", count: 3 }, { cause: "language", count: 2 }],
      acceptedAudio: ["VF"],
    },
  },
  /** A show: its latest refused search names its row and its hour. */
  showRow: {
    id: 9_908_575,
    title: "Invented Lighthouse",
    kind: "show",
    allFiltered: true,
    searchRefusals: {
      rawCount: 4,
      causes: [{ cause: "language", count: 4 }],
      acceptedAudio: ["VF"],
      season: 2,
      episode: 3,
      searchedAt: REFUSED_SHOW_SEARCHED_AT,
    },
  },
} as const satisfies Record<string, Pick<Follow, "title" | "kind" | "allFiltered" | "searchRefusals"> & { id: number }>;

export type RefusedFollow = keyof typeof REFUSED_FOLLOWS;

/**
 * The follow a pose serves, built whole: pending, searched, its refusal as the server stores it.
 *
 * @param which The posed follow.
 * @param now The epoch seconds the follow was added and is searched again around.
 * @returns The follow.
 */
export function refusedFollow(which: RefusedFollow, now: number = Math.floor(Date.now() / 1000)): Follow {
  const posed = REFUSED_FOLLOWS[which];
  return {
    title: posed.title,
    kind: posed.kind,
    year: 2025,
    status: "pending",
    showStatus: posed.kind === "show" ? "Continuing" : null,
    addedAt: now - 20 * DAY,
    nextAirDate: null,
    searches: 6,
    nextSearchAt: now + DAY,
    allFiltered: posed.allFiltered,
    searchRefusals: structuredClone(posed.searchRefusals) as Follow["searchRefusals"],
    // ITS ONE REQUEST WAITS ON THE PROFILE where a demand of it refused a release: a change searches it again.
    ...(posed.searchRefusals.causes.some((one) => one.cause === "language") ? { refusedByProfile: 1 } : {}),
    fresh: false,
    ids: posed.kind === "show" ? { tvdb: posed.id } : { tmdb: posed.id },
    poster: null,
  };
}

/** The follows posed, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Set<RefusedFollow>>();

/**
 * Poses one follow whose last search kept nothing, until the layer is next reset.
 *
 * Its poster opens a filled-in sheet (audit R1), invented like the follow: no poster, a placeholder synopsis and
 * cast, no library row, so nothing on screen is a real medium's and the follow stays unowned.
 *
 * @param which The posed follow.
 */
export function poseSearchRefusals(which: RefusedFollow): void {
  const owner = mockState();
  const follow = refusedFollow(which);
  owner.inventedSheets[follow.title] = {
    title: follow.title, kind: follow.kind, year: String(follow.year), rating: null, genres: ["drama"], runtime: null,
    overview: "Lorem ipsum dolor sit amet.", director: null, creator: null,
    cast: [{ name: "Invented Actor", role: "Invented Role" }], trailer: null, ids: follow.ids, status: "released",
    owned: false,
  };
  const held = posed.get(owner) ?? new Set<RefusedFollow>();
  held.add(which);
  posed.set(owner, held);
}

/**
 * The follows posed, as the layer serves them.
 *
 * @returns The follows, none when nothing is posed.
 */
export function refusedFollows(): Follow[] {
  return [...(posed.get(mockState()) ?? [])].map((which) => refusedFollow(which));
}
