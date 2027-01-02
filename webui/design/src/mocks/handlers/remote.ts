// The remote: the televisions, one's state, and the acts on it, as the contract says a server answers them. What a
// television does with a command is played here, so a screen sees it come true on its next read.
import SEED from "../seeds/remote.json" with { type: "json" };
import type { components } from "../../contract/types";
import { remoteDials, televisions, type Television } from "../remote-state.ts";
import { refused, type MockRequest, type MockRoute } from "../router.ts";
import { GET, POST, route } from "./shared.ts";

type Schemas = components["schemas"];

const SECOND = 1000;

type Show = { title: string; kind: string; episodes: Record<string, { number: number; title: string; duration: number }[]> };

/** The episodes of a show the televisions play, or undefined. */
export const remoteShow = (provider: string, providerId: string): Show | undefined =>
  (SEED.shows as Record<string, Show>)[`${provider}:${providerId}`];

/** What a sheet says of a film or a show the televisions play — held, since it plays — or undefined. */
export function remoteSheet(provider: string, providerId: string): Record<string, unknown> | undefined {
  const played = (SEED.televisions as { now?: { played?: Schemas["MediumPlayed"] } }[])
    .flatMap((one) => one.now?.played ?? [])
    .find((one) => one.medium?.provider === provider && one.medium.providerId === providerId);
  if (!played) return undefined;
  const show = remoteShow(provider, providerId);
  return {
    title: show?.title ?? played.title, kind: show ? "show" : "movie", year: played.year ?? null,
    poster: played.poster ?? null, owned: true, ids: { [provider]: Number(providerId) },
    ...(show ? {
      episodes: show.episodes,
      seasons: Object.entries(show.episodes).map(([number, episodes]) => ({ number: Number(number), episodes: episodes.length })),
    } : {}),
  };
}

/** The seasons read of such a show: every episode held and aired. */
export function remoteSeasons(provider: string, providerId: string) {
  const show = remoteShow(provider, providerId);
  if (!show) return undefined;
  const seasons = Object.entries(show.episodes);
  return {
    seasons: seasons.map(([number, episodes]) => ({ number: Number(number), episodes: episodes.length, offCatalogue: [] })),
    owned: Object.fromEntries(seasons.map(([number, episodes]) => [number, episodes.map((one) => one.number)])),
    aired: Object.fromEntries(seasons.map(([number, episodes]) => [number, episodes.length])),
  };
}

const off = () => refused(409, "The remote is off.", "remote.off");

const listed = () => (remoteDials.off || remoteDials.never ? [] : televisions.held);

const found = ({ parameters }: MockRequest) => listed().find((one) => String(one.device.id) === parameters.deviceId);

const gone = () => refused(404, "No such television.", "remote.device_gone");

const isSilent = (one: Television) => one.seen === true || (remoteDials.silent && one === televisions.held[0]);

/** Where the playback stands now: it moves while it plays. */
function place(one: Television): Television["now"] {
  if (!one.now) return undefined;
  const moved = one.now.state === "playing" ? Date.now() - one.at : 0;
  return { ...one.now, positionMs: Math.min(one.now.positionMs + moved, one.now.durationMs ?? Number.MAX_SAFE_INTEGER) };
}

function devices() {
  const order = { ready: 0, seen: 1 };
  const drawn = listed().map((one): Schemas["RemoteDevice"] => {
    const state = isSilent(one) ? "seen" : "ready";
    return {
      device: one.device, seenAt: Date.now() / SECOND, state,
      ...(state === "ready" && one.now?.played
        ? { playing: one.now.played, playingState: one.now.state === "paused" ? "paused" : "playing" } : {}),
    };
  });
  return {
    devices: drawn.sort((a, b) => order[a.state] - order[b.state]),
    everReady: !remoteDials.off && !remoteDials.never,
  };
}

/** As the contract says it: what is on it stands beside `now`. */
function said({ played, ...now }: NonNullable<Television["now"]>) {
  return { now, ...(played ? { played } : {}) };
}

function remote(request: MockRequest) {
  if (remoteDials.off) return off();
  const one = found(request);
  if (!one) return gone();
  const nothing = { device: one.device, controls: [], audio: [], subtitles: [], chapters: [], markers: [] };
  if (isSilent(one)) return { ...nothing, state: "silent" };
  const now = place(one);
  return {
    device: one.device, state: "ready", controls: one.controls, audio: one.audio, subtitles: one.subtitles,
    ...(one.volume === undefined ? {} : { volume: one.volume }),
    ...(now ? said(now) : {}),
    ...(now && one.queue ? {
      queue: {
        version: one.version, items: one.queue, shuffled: one.shuffled, mayShuffle: true,
        stopAfter: one.held !== undefined, editable: true,
      },
    } : {}),
    ...(one.lastAct ? { lastAct: one.lastAct } : {}),
    chapters: now ? one.chapters : [], markers: now ? one.markers : [],
  };
}

/** Puts a playback at a place, from now. */
function stand(one: Television, patch: Partial<Schemas["RemoteNow"]>): void {
  const now = place(one);
  if (!now) return;
  one.now = { ...now, ...patch };
  one.at = Date.now();
}

/** Starts one queued item. */
function start(one: Television, item: Schemas["RemoteQueueItem"]): void {
  one.now = { item: item.item, state: "playing", positionMs: 0, durationMs: item.durationMs, played: item.played };
  one.at = Date.now();
}

function neighbour(one: Television, step: number): void {
  const items = one.queue ?? [];
  const here = items.findIndex((item) => item.item === one.now?.item);
  const next = items[here + step];
  if (next) start(one, next);
}

const choose = (tracks: Schemas["RemoteTrack"][], id: number) =>
  tracks.map((track) => ({ ...track, selected: track.id === id }));

function command(request: MockRequest) {
  if (remoteDials.off) return off();
  const one = found(request);
  if (!one) return gone();
  const body = request.body as Schemas["RemoteCommandRequest"];
  if (remoteDials.refuses) return refused(409, "The television refused.", "remote.not_accepted");
  if (remoteDials.unanswered) return refused(503, "The television did not answer.", "remote.no_answer");
  if (remoteDials.moved || (body.expects.item ?? null) !== (one.now?.item ?? null)) {
    return refused(409, "The playback moved.", "remote.moved");
  }
  if (remoteDials.mute) return { taken: true };
  const value = body.value ?? 0;
  const act: Record<Schemas["RemoteVerb"], () => void> = {
    play: () => stand(one, { state: "playing" }),
    pause: () => stand(one, { state: "paused" }),
    stop: () => { one.now = undefined; },
    seek: () => stand(one, { positionMs: value }),
    next: () => neighbour(one, 1),
    previous: () => neighbour(one, -1),
    jump: () => {
      const item = one.queue?.find((held) => held.item === body.item);
      if (item) start(one, item);
    },
    audio: () => { one.audio = choose(one.audio, value); },
    subtitles: () => { one.subtitles = choose(one.subtitles, value); },
    volume: () => { one.volume = value; },
  };
  act[body.verb]();
  one.lastAct = { verb: body.verb, at: Date.now() / SECOND, mine: true };
  return { taken: true };
}

/** The episodes a play asks for, in the order asked. */
function chosen(body: Schemas["RemotePlayRequest"], show: Show): Schemas["RemoteQueueItem"][] {
  const all = Object.entries(show.episodes).flatMap(([season, episodes]) => episodes.map((episode) => ({
    season: Number(season), ...episode,
  })));
  // ONE EPISODE STARTS, AND THOSE AIRED AFTER IT FOLLOW, as on the server.
  const first = all.findIndex((one) => one.season === body.season && one.number === body.episode);
  // « Continuer » starts where a television left the show.
  const left = televisions.held.flatMap((held) => held.now?.played ?? [])
    .find((played) => played.medium?.providerId === body.medium.providerId);
  const here = all.findIndex((one) => one.season === left?.season && one.number === left?.episode);
  const wanted = body.scope === "episode" ? (first < 0 ? [] : all.slice(first))
    : body.scope === "next" ? all.slice(Math.max(here, 0))
    : all.filter((one) => body.scope !== "season" || one.season === body.season);
  if (body.order === "random") wanted.reverse();
  return wanted.map((one) => ({
    item: `s${one.season}e${one.number}`, durationMs: one.duration * 60 * SECOND,
    played: {
      kind: "episode", showTitle: show.title, season: one.season, episode: one.number, title: one.title, medium: body.medium,
    },
  }));
}

function play(request: MockRequest) {
  if (remoteDials.off) return off();
  const one = found(request);
  if (!one) return gone();
  const body = request.body as Schemas["RemotePlayRequest"];
  if (remoteDials.refuses) return refused(409, "The television refused.", "remote.not_accepted");
  if (one.now && body.replaces !== one.now.item) return refused(409, "The playback moved.", "remote.moved");
  if (remoteDials.stuck) return { taken: true };
  const show = remoteShow(body.medium.provider, body.medium.providerId);
  const known = televisions.held.flatMap((held) => held.now?.played ?? [])
    .find((played) => played.medium?.providerId === body.medium.providerId);
  const items = show ? chosen(body, show) : [{
    item: `m${body.medium.providerId}`, durationMs: one.now?.durationMs ?? undefined,
    played: known ?? { kind: "movie" as const, medium: body.medium },
  }];
  const first = items[0];
  if (!first) return refused(404, "Nothing of it is held.", "media.not_found");
  start(one, { ...first, durationMs: first.durationMs ?? SEED.televisions[1].now!.durationMs });
  stand(one, { positionMs: body.positionMs ?? 0 });
  one.queue = show ? items : undefined;
  one.held = undefined;
  one.version += 1;
  return { taken: true };
}

/** « Continuer sur… »: the other television plays what the first did, at its place, and the first stops. */
function move(request: MockRequest) {
  if (remoteDials.off) return off();
  const one = found(request);
  if (!one) return gone();
  const body = request.body as Schemas["ContinuePlaybackRequest"];
  const from = listed().find((other) => other.device.id === body.fromDevice);
  const now = from && place(from);
  if (!from || !now) return refused(404, "This playback has ended.", "playback.ended");
  if (remoteDials.refuses) return refused(409, "The television refused.", "remote.not_accepted");
  if (remoteDials.unanswered) return refused(503, "The television did not answer.", "remote.no_answer");
  if (body.expects && body.expects !== now.item) return refused(409, "The playback moved.", "remote.moved");
  if (one.now && body.replaces !== one.now.item) return refused(409, "The playback moved.", "remote.moved");
  if (remoteDials.stuck) return refused(409, "The television never played it.", "remote.not_started");
  one.now = { ...now };
  one.at = Date.now();
  one.queue = from.queue && structuredClone(from.queue);
  one.held = undefined;
  one.version += 1;
  one.audio = structuredClone(from.audio);
  one.subtitles = structuredClone(from.subtitles);
  if (remoteDials.both) return { outcome: "both" };
  from.now = undefined;
  from.lastAct = { verb: "stop", at: Date.now() / SECOND, mine: true };
  return { outcome: "moved" };
}

function change(request: MockRequest) {
  if (remoteDials.off) return off();
  const one = found(request);
  if (!one) return gone();
  const body = request.body as Schemas["RemoteQueueRequest"];
  if (remoteDials.moved || body.expectsVersion !== one.version) return refused(409, "The queue moved.", "remote.moved");
  if (remoteDials.mute) return { taken: true };
  const queue = one.queue ?? [];
  const here = queue.findIndex((item) => item.item === one.now?.item);
  const done = queue.slice(0, here + 1);
  let ahead = queue.slice(here + 1);
  const named = queue.find((item) => item.item === body.item);
  /** Behind the place named, or at the head of what follows. */
  const behind = (list: Schemas["RemoteQueueItem"][], item: Schemas["RemoteQueueItem"]) => {
    const at = list.findIndex((held) => held.item === body.after) + 1;
    return [...list.slice(0, at), item, ...list.slice(at)];
  };
  if (body.act === "remove") ahead = ahead.filter((item) => item !== named);
  if (body.act === "move" && named) ahead = behind(ahead.filter((item) => item !== named), named);
  if (body.act === "shuffle") { ahead = [...ahead.slice(1), ...ahead.slice(0, 1)]; one.shuffled = true; }
  if (body.act === "order") {
    const held = new Map(queue.map((item) => [item.item, item]));
    ahead = (body.items ?? []).flatMap((id) => held.get(id) ?? []);
    const removed = (body.items ?? []).filter((id) => !held.has(id));
    ahead.push(...(one.held ?? []).filter((item) => removed.includes(item.item)));
    one.shuffled = false;
  }
  if (body.act === "add" && body.medium) {
    const show = remoteShow(body.medium.provider, body.medium.providerId);
    const added = show
      ? chosen({ medium: body.medium, kind: "show", scope: "episode", season: body.season, episode: body.episode }, show)[0]
      : { item: `m${body.medium.providerId}`, played: { kind: "movie" as const, medium: body.medium } };
    if (added) ahead = body.after ? behind(ahead, added) : [...ahead, added];
  }
  if (body.act === "stopAfter") {
    if (body.on) { one.held = ahead; ahead = []; } else { ahead = one.held ?? ahead; one.held = undefined; }
  }
  one.queue = [...done, ...ahead];
  one.version += 1;
  return { taken: true };
}

/** Where « continue » would start: the place of what that television last showed of this medium. */
function resume(request: MockRequest) {
  if (remoteDials.off) return off();
  const one = found(request);
  if (!one) return gone();
  const providerId = request.query.get("providerId");
  const held = televisions.held.find((television) => television.now?.played?.medium?.providerId === providerId);
  const now = held && place(held);
  if (!now) return {};
  const { season, episode } = now.played!;
  return {
    positionMs: Math.round(now.positionMs), ...(season != null && episode != null ? { season, episode } : {}),
  };
}

/** Every route of the remote. */
export function remoteRoutes(): MockRoute[] {
  return [
    route("readRemoteDevices", GET, "/remote/devices", devices),
    route("readRemote", GET, "/remote/devices/{deviceId}", remote),
    route("readRemoteResume", GET, "/remote/devices/{deviceId}/resume", resume),
    route("commandRemote", POST, "/remote/devices/{deviceId}/commands", command),
    route("playOnDevice", POST, "/remote/devices/{deviceId}/play", play),
    route("changeRemoteQueue", POST, "/remote/devices/{deviceId}/queue", change),
    route("continuePlayback", POST, "/remote/devices/{deviceId}/continue", move),
    route("stopPlayback", POST, "/playback/now/{playId}/stop", off),
  ];
}
