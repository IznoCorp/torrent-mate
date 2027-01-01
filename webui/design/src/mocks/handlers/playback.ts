// What plays on the Plex server and what was watched, as the server answers a
// server nobody watches: no seed holds a playback. The screens' lot gives these
// reads their states.
import { GET, route } from "./shared";
import { refused, type MockRoute } from "../router";
import type { Schemas } from "../../lib/contract-schemas";

/** Every route of the playback's reads. */
export function playbackRoutes(): MockRoute[] {
  return [
    route("readPlaybacks", GET, "/playback/now", () => ({ plex: "away", playbacks: [] as Schemas["Playback"][] })),
    route("readViewings", GET, "/playback/viewings", () => ({ total: 0, viewings: [] as Schemas["Viewing"][] })),
    route("readViewingChoices", GET, "/playback/viewings/choices", () => ({ people: [], devices: [] })),
    route("readViewingPoster", GET, "/playback/viewings/{viewingId}/poster",
      () => refused(404, "No picture is held of this viewing.", "media.not_found")),
    route("readMediumViewings", GET, "/media/{provider}/{providerId}/viewings", () => ({ people: [] })),
  ];
}
