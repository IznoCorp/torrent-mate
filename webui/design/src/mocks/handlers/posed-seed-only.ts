// A film INVENTED for row 866's states, and the torrent of one kept for seeding only (the contract's `seedOnly`).
//
// INVENTED, never a seed's: no real title, poster nor figure is shown for the states row 866 adds — the
// closure of the triage, the sheet of a removed follow, and Trackers → Torrents' « gardé pour le partage seul ».
// A DERIVATION, SHOWN AS ONE: the engine grabs, closes and marks; the layer poses what it would serve.
import { mockState } from "../state";
import { trackersState } from "../trackers-state";
import type { HeldCard } from "../held-card";

// The in-flight row the invented film is laid like: a medium taken, its download running.
const TEMPLATE_AT = 4;
// The year the invented films are of: none a real release could be confused with.
const INVENTED_YEAR = 2031;
// A torrent's hash is forty hexadecimal figures; the invented one's spells its tmdb number.
const HASH_LENGTH = 40;

/** What an invented in-flight film carries besides its title. */
export type InventedFlight = {
  /** Its requester, as the queue serves it — `followRemoved` for a follow removed since the grab. */
  requester?: HeldCard["requester"];
};

/**
 * Its release line, as its torrent would carry it.
 *
 * @param title The invented title.
 * @returns The line.
 */
function releaseOf(title: string): string {
  return `${title.replace(/\s+/g, ".")}.${INVENTED_YEAR}.MULTi.1080p.WEB-DL.H264-NOGRP`;
}

/**
 * Gives an invented film the filled-in sheet its tappable poster opens (audit R1).
 *
 * Invented like the film: no poster, a placeholder synopsis and cast, the invented year, and not owned, so nothing on
 * screen is a real medium's. A film already given one keeps it.
 *
 * @param title The invented title.
 * @param tmdb Its invented provider number.
 */
function inventSheet(title: string, tmdb: number): void {
  const sheets = mockState().inventedSheets;
  if (sheets[title] !== undefined) return;
  sheets[title] = {
    title, kind: "movie", year: String(INVENTED_YEAR), rating: null, genres: ["drama"], runtime: null,
    overview: "Lorem ipsum dolor sit amet.", director: null, creator: null,
    cast: [{ name: "Invented Actor", role: "Invented Role" }], trailer: null, ids: { tmdb: String(tmdb) },
    status: "released", owned: false,
  };
}

/**
 * Poses an invented film in « En cours », its download running, laid like a seeded row, and its sheet.
 *
 * @param title The invented title.
 * @param tmdb Its invented provider number.
 * @param extra Its requester.
 */
export function poseInventedFlight(title: string, tmdb: number, extra: InventedFlight = {}): void {
  const state = mockState();
  const template = state.inFlight[TEMPLATE_AT] ?? state.inFlight[0];
  if (template === undefined || state.inFlight.some((row) => row.title === title)) return;
  inventSheet(title, tmdb);
  state.inFlight.unshift({
    ...structuredClone(template),
    title, kind: "movie", season: null, episode: null, release: releaseOf(title), secondaryLine: undefined,
    acquisitionId: `wanted-invented-${tmdb}`, journeyId: undefined, mediaId: undefined,
    ids: { tmdb: String(tmdb) }, poster: null, overview: undefined,
    ...(extra.requester === undefined ? {} : { requester: extra.requester }),
  } as HeldCard);
}

/**
 * Poses the torrent of an invented film grabbed here then kept for seeding only: never filed (row 866), and its sheet.
 *
 * @param title The invented title.
 * @param tmdb Its invented provider number.
 */
export function poseSeedOnlyTorrent(title: string, tmdb: number): void {
  const downloads = trackersState().downloads;
  const name = releaseOf(title);
  const [template] = downloads;
  if (template === undefined || downloads.some((entry) => entry.name === name)) return;
  inventSheet(title, tmdb);
  downloads.unshift({
    ...structuredClone(template),
    infoHash: String(tmdb).padStart(HASH_LENGTH, "0"),
    name, title, kind: "movie", season: null, episode: null, state: "seeding", progress: 1,
    ids: { tmdb: String(tmdb) }, poster: null, provenance: "seedOnly", crossSeed: null, deferral: null, folder: null, tracker: null,
  } as (typeof downloads)[number]);
}
