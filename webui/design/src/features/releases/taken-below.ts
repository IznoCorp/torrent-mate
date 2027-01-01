// WHAT IS ALREADY TAKEN STAYS: a show's floor raised does not ask again for a release taken, nor for an episode held.
// The save says it only where something of the show is known to sit below the new floor: the release a card says it
// follows, by its name, and the library's files, by what was read of them.
import type { Schemas } from "../../lib/contract-schemas";

/** The resolutions, lowest first. */
const RANKS = ["480p", "720p", "1080p", "2160p"];

/**
 * Whether a resolution sits below a floor.
 *
 * @param resolution The resolution, or nothing where none is stated.
 * @param floor The floor's rank.
 * @returns True when it is one of the known ones, under the floor.
 */
function under(resolution: string | null | undefined, floor: number): boolean {
  const rank = RANKS.indexOf(resolution?.toLowerCase() ?? "");
  return rank !== -1 && rank < floor;
}

/**
 * Whether something of a show is already taken or held below a floor.
 *
 * @param floor The floor in force, or null for none.
 * @param show The follow, by its provider ids.
 * @param cards The acquisition cards.
 * @param videos The library's files of the show.
 * @returns True when one is.
 */
export function takenBelow(
  floor: string | null | undefined,
  show: { ids: Schemas["Follow"]["ids"] },
  cards: readonly Pick<Schemas["QueueCard"], "ids" | "release">[],
  videos: readonly Pick<Schemas["VideoFile"], "tracks">[],
): boolean {
  const rank = RANKS.indexOf(floor ?? "");
  if (rank === -1) return false;
  const same = (ids: object | null | undefined) =>
    Object.entries(ids ?? {}).some(([provider, id]) => id != null && (show.ids as Record<string, unknown>)[provider] === id);
  return videos.some((video) => under(video.tracks?.resolution, rank))
    || cards.some((card) => same(card.ids) && under(card.release?.match(/\b(480p|720p|1080p|2160p)\b/i)?.[1], rank));
}
