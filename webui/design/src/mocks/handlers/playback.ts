// What plays on the Plex server and what was watched, as the server answers a
// server nobody watches: no seed holds a playback. The screens' lot gives these
// reads their states.
import { GET, POST, route } from "./shared";
import { refused, type MockRoute } from "../router";
import type { Schemas } from "../../lib/contract-schemas";

/** What the server answers while the remote is off. */
const off = () => refused(409, "The remote is off.", "remote.off");

/** Every route of the playback and of its remote. */
export function playbackRoutes(): MockRoute[] {
  return [
    route("readPlaybacks", GET, "/playback/now", () => ({ plex: "away", playbacks: [] as Schemas["Playback"][] })),
    route("readViewings", GET, "/playback/viewings", () => ({ total: 0, viewings: [] as Schemas["Viewing"][] })),
    route("readViewingChoices", GET, "/playback/viewings/choices", () => ({ people: [], devices: [] })),
    route("readViewingPoster", GET, "/playback/viewings/{viewingId}/poster",
      () => refused(404, "No picture is held of this viewing.", "media.not_found")),
    route("readMediumViewings", GET, "/media/{provider}/{providerId}/viewings", () => ({ people: [] })),
    // The remote is off until its trial: no device, and every act refused as the server refuses it.
    route("readRemoteDevices", GET, "/remote/devices", () => ({ devices: [] as Schemas["RemoteDevice"][] })),
    // A device that says nothing: no control is drawn.
    route("readRemote", GET, "/remote/devices/{deviceId}", () => ({
      device: { id: 1, name: "Apple TV", kind: "appleTv" }, state: "silent", controls: [], audio: [], subtitles: [],
    })),
    route("commandRemote", POST, "/remote/devices/{deviceId}/commands", off),
    route("playOnDevice", POST, "/remote/devices/{deviceId}/play", off),
    route("changeRemoteQueue", POST, "/remote/devices/{deviceId}/queue", off),
    route("stopPlayback", POST, "/playback/now/{playId}/stop", off),
  ];
}
