// The episodes the provider's catalogue does not know, as the server serves and answers them.
//
// THE SEED HOLDS NONE: a dial (`setOffCatalogue`) gives the queue its shows. An accepted file leaves the queue and
// comes back when that is taken back.
import { GET, POST, field, route } from "./shared";
import { mockState } from "../state";
import { refused, type MockRoute } from "../router";
import type { Schemas } from "../../lib/contract-schemas";

type Show = Schemas["OffCatalogueShow"];
type File = Schemas["OffCatalogueFile"];
type Named = Pick<Schemas["OffCatalogueEpisode"], "ref" | "season" | "episode" | "lastEpisode">;
type Shown = Schemas["OffCatalogueEpisode"];

/** What tells an episode of the queue, whatever its file. */
const keyOf = ({ ref, season, episode, lastEpisode }: Named) =>
  [ref.provider, ref.providerId, season, episode, lastEpisode].join(":");

/** What tells a file shown from another under the same numbers. */
const shownAs = (one: Shown) => [keyOf(one), one.name, one.sizeBytes].join(":");

/** The files nobody answered, by show; a show with none left is not served. */
function waiting(): Show[] {
  const { shows, accepted } = mockState().offCatalogue;
  const waits = (show: Show, file: File) => !accepted.includes(keyOf({ ref: show.ref, ...file }));
  return shows.map((show) => ({ ...show, files: show.files.filter((file) => waits(show, file)) }))
    .filter((show) => show.files.length > 0);
}

/** The files said right that are still what the catalogue does not know, by show. */
function saidRight(): Show[] {
  const { shows, accepted } = mockState().offCatalogue;
  return shows.map((show) => ({ ...show, files: show.files.filter((file) => accepted.includes(keyOf({ ref: show.ref, ...file }))) }))
    .filter((show) => show.files.length > 0);
}

/** Every route of the queue. */
export function offCatalogueRoutes(): MockRoute[] {
  return [
    route("readOffCatalogue", GET, "/library/off-catalogue", () => ({
      shows: waiting(), accepted: saidRight(), uncompared: 0, unplaced: mockState().offCatalogue.unplaced,
    })),
    route("acceptOffCatalogue", POST, "/library/off-catalogue/accept", (request) => {
      const state = mockState().offCatalogue;
      const right = field(request.body, "accepted") === true;
      const asked = (field(request.body, "episodes") ?? []) as Shown[];
      const keys = [...new Set(asked.map(keyOf))];
      const there = (right ? waiting() : saidRight()).flatMap((show) => show.files.map((file) => ({ ref: show.ref, ...file })))
        .filter((one) => keys.includes(keyOf(one))).map(shownAs);
      if (asked.length === 0 || there.sort().join() !== asked.map(shownAs).sort().join())
        return refused(409, "the list changed", "library.folders_changed");
      state.accepted = right ? [...state.accepted, ...keys] : state.accepted.filter((one) => !keys.includes(one));
      return { episodes: asked.length };
    }),
  ];
}
