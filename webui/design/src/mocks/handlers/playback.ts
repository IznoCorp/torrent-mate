// « Lecture »: what plays, the history and a medium's viewers, as the four reads of design.md answer them.
//
// EVERY PERSON, DEVICE AND TITLE IS INVENTED (`seeds/playback.json`). WHAT THE READER SEES IS CUT HERE, as the server
// cuts it: oneself always; `playback.see.home` adds what plays NOW for the owner and the home; `playback.see.all` adds
// everybody, now and in the history.
import SEED from "../seeds/playback.json" with { type: "json" };
import type { components } from "../../contract/types";
import { signedInId, signedInRights } from "../identity.ts";
import { playbackDials } from "../playback-state.ts";
import { scenario } from "../scenario.ts";
import { refused, type MockRequest, type MockRoute } from "../router.ts";
import { GET, POST, route } from "./shared.ts";

type Schemas = components["schemas"];
type Person = Schemas["Person"];
type Played = Schemas["MediumPlayed"];
type Device = Schemas["PlaybackDevice"];
type Viewing = Schemas["Viewing"];
type Seeded = (typeof SEED.viewings)[number] & Partial<Omit<Viewing, "played" | "person" | "device">>;

const SECONDS_IN_A_DAY = 86_400;
const DEFAULT_LIMIT = 50;
const MOST = 200;
// How long ago Plex was last heard, when it no longer is.
const AWAY_SECONDS = 12 * 60;
// The instant the playbacks' places were true, so a bar moves from one read to the next.
const STARTED = Date.now() / 1000;

/** The person the signed-in account is; none for an account with no Plex link. */
const me = (): number | undefined => (SEED.accounts as Record<string, number>)[signedInId()];

function person(id: number): Person {
  const seeded = SEED.people.find((one) => one.id === id)!;
  return { ...seeded, circle: seeded.circle as Person["circle"], me: id === me() };
}

const device = (id: number | undefined) => SEED.devices.find((one) => one.id === id) as Device | undefined;

/** Whose playbacks the reader sees now. */
function seenNow(id: number): boolean {
  const rights = signedInRights();
  if (id === me() || rights.holds("playback.see.all")) return true;
  return rights.holds("playback.see.home") && person(id).circle !== "friend";
}

/** Whose viewings the reader sees in the history. */
const seenPast = (id: number) => id === me() || signedInRights().holds("playback.see.all");

function playbacks() {
  if (playbackDials.idle) return [];
  return SEED.playbacks.filter((one) => seenNow(one.person)).map((one) => {
    const { person: who, device: on, startedAgoSeconds, played, ...rest } = one;
    return {
      ...rest, person: person(who), device: device(on)!, played: played as Played,
      positionAt: STARTED, startedAt: STARTED - startedAgoSeconds, commandable: false, stoppable: false,
    };
  });
}

/** The day the seeds count from, at midnight. */
const today = () => Date.parse(`${scenario().now}T00:00:00Z`) / 1000;

function viewing(seeded: Seeded): Viewing {
  const [hour, minute] = seeded.at.split(":").map(Number);
  const start = today() - seeded.days * SECONDS_IN_A_DAY + hour * 3600 + minute * 60 + (seeded.minuteSeconds ?? 0);
  const { days: _days, at: _at, heard, minuteSeconds: _seconds, person: who, device: on, played, ...rest } = seeded;
  return {
    ...(rest as Omit<Viewing, "person" | "played">),
    person: person(who), played: played as Played,
    ...(on === undefined ? {} : { device: device(on) }),
    ...(heard ? { startedAt: start, endedAt: start + (seeded.watchedSeconds ?? 0) } : { endedAt: start }),
  };
}

const ended = (one: Viewing) => one.endedAt ?? one.startedAt ?? 0;

/** The history the reader may see, newest first. */
const history = (): Viewing[] =>
  (SEED.viewings as Seeded[]).filter((one) => seenPast(one.person)).map(viewing)
    .sort((a, b) => ended(b) - ended(a) || b.id - a.id);

function asked({ query }: MockRequest) {
  const number = (name: string) => (query.get(name) === null ? null : Number(query.get(name)));
  const who = number("person");
  const on = number("device");
  const from = number("from");
  const to = number("to");
  const kind = query.get("kind");
  const words = (query.get("q") ?? "").trim().toLocaleLowerCase();
  const found = history().filter((one) =>
    (who === null || one.person.id === who) && (on === null || one.device?.id === on)
    && (from === null || ended(one) >= from) && (to === null || ended(one) < to)
    && (kind === null || one.played.kind === kind)
    && (words === "" || `${one.played.showTitle ?? ""} ${one.played.title ?? ""}`.toLocaleLowerCase().includes(words)));
  const offset = number("offset") ?? 0;
  const limit = Math.min(number("limit") ?? DEFAULT_LIMIT, MOST);
  return { total: found.length, viewings: found.slice(offset, offset + limit) };
}

function choices() {
  const seen = history();
  const who = new Set(seen.map((one) => one.person.id));
  const on = new Set(seen.map((one) => one.device?.id));
  return {
    people: SEED.people.filter((one) => who.has(one.id)).map((one) => person(one.id)),
    devices: SEED.devices.filter((one) => on.has(one.id)) as Device[],
    since: seen.length ? ended(seen[seen.length - 1]) : null,
  };
}

function viewers({ parameters }: MockRequest) {
  const held = (SEED.viewers as Record<string, (typeof SEED.viewers)["tvdb:403245"]>)[`${parameters.provider}:${parameters.providerId}`];
  const live = new Set(playbacks().map((one) => one.person.id));
  return {
    people: (held ?? []).filter((one) => seenPast(one.person)).map(({ lastDays, person: who, playing, ...one }) => ({
      ...one, person: person(who), lastAt: today() - lastDays * SECONDS_IN_A_DAY, playing: playing && live.has(who),
    })),
  };
}

/** What the server answers while the remote is off. */
const off = () => refused(409, "The remote is off.", "remote.off");

/** Every route of « Lecture » and of its remote. */
export function playbackRoutes(): MockRoute[] {
  return [
    route("readPlaybacks", GET, "/playback/now", () => ({
      heardAt: Date.now() / 1000 - (playbackDials.away ? AWAY_SECONDS : 0),
      plex: playbackDials.away ? "away" : "heard",
      playbacks: playbacks(),
    })),
    route("readViewings", GET, "/playback/viewings", asked),
    route("readViewingChoices", GET, "/playback/viewings/choices", choices),
    route("readViewingPoster", GET, "/playback/viewings/{viewingId}/poster",
      () => refused(404, "No picture is held of this viewing.", "media.not_found")),
    route("readMediumViewings", GET, "/media/{provider}/{providerId}/viewings", viewers),
    route("readEpisodeStill", GET, "/media/{provider}/{providerId}/episodes/{season}/{episode}/still",
      () => refused(404, "No picture is held of this episode.", "media.not_found")),
    // The layer commands no device: none is listed, and every act is refused as by a server whose remote is off.
    route("readRemoteDevices", GET, "/remote/devices", () => ({
      devices: [] as Schemas["RemoteDevice"][], everReady: false,
    })),
    // A device that says nothing: no control is drawn.
    route("readRemote", GET, "/remote/devices/{deviceId}", () => ({
      device: { id: 1, name: "Apple TV", kind: "appleTv" }, state: "silent", controls: [], audio: [], subtitles: [],
      chapters: [], markers: [],
    })),
    route("readRemoteResume", GET, "/remote/devices/{deviceId}/resume", () => ({})),
    route("commandRemote", POST, "/remote/devices/{deviceId}/commands", off),
    route("playOnDevice", POST, "/remote/devices/{deviceId}/play", off),
    route("changeRemoteQueue", POST, "/remote/devices/{deviceId}/queue", off),
    route("stopPlayback", POST, "/playback/now/{playId}/stop", off),
  ];
}
