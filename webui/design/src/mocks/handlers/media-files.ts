// THE FILES A DELETION OF ONE HELD MEDIUM WOULD REMOVE.
//
// The server measures the medium's media folders on its disks; this layer holds no
// disk, so it COMPOSES the same answer from what it does hold, and from a seed for
// every figure: a film is one video named after its title, a show one video per
// episode it holds (the seasons read's own held numbers), each of the size its
// kind's seed gives, beside the side files that seed counts. A medium the library
// does not hold answers 404 `media.not_found`, as the server does.
import LIBRARY_FILES from "../seeds/library-files.json" with { type: "json" };
import { GET, route } from "./shared.ts";
import { holdersOf, incompleteHolding, type MediaRef } from "./membership.ts";
import { seasonsAnswerFor } from "./media.ts";
import { mockState } from "../state.ts";
import { refused, type MockRequest, type MockRoute } from "../router.ts";

/** What a held medium is, for the seed to say how big its files are. */
type Kind = keyof typeof LIBRARY_FILES;

/** The width of an episode number in a composed file name. */
const NUMBER_WIDTH = 2;

/**
 * Writes one episode's file name: the title, the season and the episode.
 *
 * @param title The show's title.
 * @param season The season number.
 * @param episode The episode number.
 * @param extension The file's extension.
 * @returns The name.
 */
function episodeName(title: string, season: string, episode: number, extension: string): string {
  const two = (value: number | string) => String(value).padStart(NUMBER_WIDTH, "0");
  return `${title} - S${two(season)}E${two(episode)}.${extension}`;
}

/**
 * Answers the files of one held medium.
 *
 * @param request The request, its identity in the path.
 * @returns The videos by name and size and the other files counted, or a refusal.
 */
function mediaFiles(request: MockRequest) {
  const ref = { provider: request.parameters.provider, providerId: request.parameters.providerId } as MediaRef;
  const row = holdersOf(mockState().library, ref)[0];
  const show = incompleteHolding(ref);
  if (row === undefined && show === undefined)
    return refused(404, "no library row holds this id", "media.not_found");
  const kind: Kind = row?.kind === "movie" ? "movie" : "show";
  const title = row?.title ?? show?.title ?? "";
  const facts = LIBRARY_FILES[kind];
  const names =
    kind === "movie"
      ? [`${title}.${facts.extension}`]
      : Object.entries(seasonsAnswerFor(title, row?.ids ?? show?.ids ?? undefined).owned).flatMap(
          ([season, held]) => held.map((episode) => episodeName(title, season, episode, facts.extension)),
        );
  return {
    videos: names.sort().map((name) => ({ name, sizeBytes: facts.videoBytes, tracks: facts.tracks })),
    trailerFiles: facts.trailerFiles,
    trailerBytes: facts.trailerBytes,
    sideFiles: facts.sideFiles,
    sideBytes: facts.sideBytes,
    unread: 0,
    unplacedSubtitles: [],
    unplacedVideos: [],
  };
}

/** Every route this subject answers. */
export function mediaFilesRoutes(): MockRoute[] {
  return [route("readMediaFiles", GET, "/media/{provider}/{providerId}/files", mediaFiles)];
}
