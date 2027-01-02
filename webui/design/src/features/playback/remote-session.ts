// WHAT THIS DEVICE'S REMOTE HOLDS between two reads: the television commanded, the commands out, the one message, the
// taps not yet sent, what is starting and what ended. Shared by the remote, the strip and the sheet, so one tap is one
// command wherever it was made.
//
// TAKEN, THEN TRUE. A command stays pending until the television's own state shows it; five seconds later « it did not
// answer » is said. Nothing is pretended, and no command is ever kept to be sent later (`write-holding.ts`).
import { useSyncExternalStore } from "react";
import i18next from "i18next";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { isRequestFailure, send, sharedQueryClient } from "../../lib/query-client";
import { REMOTE_KEY } from "../../lib/query-keys";
import { readCondition } from "../../lib/relay-condition";
import { added, answered, landing, type Jumps, type Message, type Pending } from "./remote-model";
import { spokenOf } from "./remote-time";
import { codeOf, placeOf, titleOf } from "./words";

type Played = Schemas["MediumPlayed"];
type PlayRequest = Schemas["RemotePlayRequest"];
type QueueRequest = Schemas["RemoteQueueRequest"];
type Verb = Schemas["RemoteVerb"];

/** The message on the plate: its words, and what its one act runs. */
export type Said = Message & { id: number; run?: () => void };

/** What is starting on a television, drawn before its picture arrives. */
export type Starting = {
  deviceId: number;
  title: string;
  sub?: string;
  poster?: string | null;
  /** The item the television played before, so the new one is told from it. */
  from: string | null;
  stuck: boolean;
  request: PlayRequest;
};

/** What stopped on a television, so it can be taken up again. */
export type Ended = { played: Played; positionMs: number; by: "stop" | "end" };

/** What the remote's surfaces draw from. */
export type RemoteState = {
  deviceId: number | null;
  pending: Partial<Record<Pending["verb"], Pending>>;
  message: Said | null;
  jumps: Jumps | null;
  /** Where a jump or a slide is about to land, milliseconds. */
  target: number | null;
  starting: Starting | null;
  ended: Partial<Record<number, Ended>>;
  recent: Recent[];
  /** The season whose episodes are listed, once another than the one that plays is chosen; `of` is its show. */
  season: { of: string; number: number } | null;
};

/** A title this device started: nothing is learnt about others. */
export type Recent = { provider: string; id: string; kind: "movie" | "show"; title: string; poster?: string | null };

/** How long a command waits for the television to show it. */
const ANSWER_MS = 5_000;
/** How long the taps are gathered after the last one. */
const GATHER_MS = 420;
/** How long the plate says something. */
const SAID_MS = 6_000;
/** How long a wrong « next » can be undone. */
const UNDO_MS = 20_000;
const CHAPTER_UNDO_MS = 8_000;
/** How long a start may take before it is said not to have begun. */
const STUCK_MS = 12_000;
/** The reads asked again while a command is out, beside the events: the television may answer without one. */
const ASKED_AGAIN_MS = [900, 2_500, 4_500];
const RECENT_MOST = 4;
const DEVICE_KEY = "tm.remote.device";
const RECENT_KEY = "tm.remote.recent";

const say = (key: string, values: Record<string, string | number> = {}): string =>
  i18next.t(`screens.playback.remote.msg.${key}`, values);

/** This device's own memory; a browser without storage simply remembers nothing. */
function kept<Value>(key: string, fallback: Value): Value {
  try {
    const raw = globalThis.localStorage?.getItem(key);
    return raw ? JSON.parse(raw) as Value : fallback;
  } catch {
    return fallback;
  }
}

function keep(key: string, value: unknown): void {
  try {
    globalThis.localStorage?.setItem(key, JSON.stringify(value));
  } catch {
    // Nothing is lost that the next tap does not give back.
  }
}

const initial = (): RemoteState => ({
  deviceId: kept<number | null>(DEVICE_KEY, null), pending: {}, message: null, jumps: null, target: null,
  starting: null, ended: {}, recent: kept<Recent[]>(RECENT_KEY, []), season: null,
});

let state: RemoteState = initial();
const listeners = new Set<() => void>();
const timers = new Map<string, ReturnType<typeof setTimeout>>();
/** What was last read of each television, to tell what changed. */
const lastRead = new Map<number, Remote>();
/** What each command out says once it is true. */
const onTrue = new Map<Pending["verb"], () => void>();
/** The televisions whose stop this device asked. */
const stopAsked = new Set<number>();
/** The subtitles put on for one passage, and where it ends. */
const passages = new Map<number, number>();
/** What a start says once the television plays it. */
const startedThen = new Map<number, () => void>();
/** The item the waiting jumps were tapped on. */
let gathered: string | null = null;
let saidId = 0;

/** The state now. */
export const remoteState = (): RemoteState => state;

function write(patch: Partial<RemoteState>): void {
  state = { ...state, ...patch };
  for (const listener of listeners) listener();
}

function later(name: string, ms: number, run: () => void): void {
  clearTimeout(timers.get(name));
  timers.set(name, setTimeout(run, ms));
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The state, as a component follows it. */
export const useRemoteState = (): RemoteState => useSyncExternalStore(subscribe, remoteState, remoteState);

/** Forgets what the account that leaves did here: the titles it started are not for the next one. */
export function forgetRemote(): void {
  try {
    globalThis.localStorage?.removeItem(RECENT_KEY);
  } catch {
    // A browser without storage kept nothing.
  }
  resetRemoteSession();
}

/** Puts everything back. */
export function resetRemoteSession(): void {
  for (const timer of timers.values()) clearTimeout(timer);
  timers.clear();
  lastRead.clear();
  onTrue.clear();
  stopAsked.clear();
  passages.clear();
  startedThen.clear();
  gathered = null;
  state = initial();
  for (const listener of listeners) listener();
}

/** Says something on the plate, with at most one act, for a while. */
export function tell(text: string, more: Omit<Said, "id" | "text"> = {}, ms = SAID_MS): void {
  saidId += 1;
  write({ message: { id: saidId, text, ...more } });
  later("message", ms, () => write({ message: null }));
}

/** Takes the plate's message off. */
export function hush(): void {
  clearTimeout(timers.get("message"));
  write({ message: null });
}

/** The television commanded from now on, remembered on this device. */
export function chooseDevice(deviceId: number): void {
  keep(DEVICE_KEY, deviceId);
  write({ deviceId, message: null, jumps: null, target: null });
}

/** Lists another season of the show that plays. */
export function chooseSeason(show: string, number: number): void {
  write({ season: { of: show, number } });
}

function askAgain(deviceId: number): void {
  void sharedQueryClient?.invalidateQueries({ queryKey: [...REMOTE_KEY, String(deviceId)] });
}

const lost = (): boolean => readCondition().condition === "lost" || globalThis.navigator?.onLine === false;

/**
 * What the television plays now, if it is still the item the person acted on.
 *
 * AN ACT KEPT FOR LATER (a retry, the jumps gathered, « back to 21:14 ») IS ON THAT ITEM ALONE: sent on what plays since,
 * it stopped somebody else's film and passed an episode nobody saw.
 *
 * @param remote What the person was looking at.
 * @returns It as last read; null once another item plays, which is said.
 */
function stillOn(remote: Remote): Remote | null {
  const read = lastRead.get(remote.device.id) ?? remote;
  if (read.now?.item === remote.now?.item) return read;
  write({ target: null });
  tell(say("moved"));
  return null;
}

/** What says an act's outcome: the remote's plate, or the page it was made from. */
export type Voice = typeof tell;

/** What a refusal comes to on the plate, and what is read again because of it. */
function refusedWith(
  failure: unknown, verb: Pending["verb"], deviceId: number, retry: () => void, voice: Voice = tell,
): void {
  if (!isRequestFailure(failure)) {
    voice(say("lostAfter"), { tone: "danger" });
    return;
  }
  const code = String(failure.code ?? "");
  if (code === "remote.moved") {
    voice(say(verb === "next" || verb === "previous" ? "movedNeighbour" : "moved"));
  } else if (code === "remote.no_answer") {
    voice(say("notAnswered"), { tone: "warn", actText: say("retry"), act: "retry", run: retry }, ANSWER_MS * 2);
  } else if (code === "remote.episode_needed" || code === "media.not_found") {
    voice(i18next.t(`refusals.${code}`), { tone: "warn" });
  } else if (code === "remote.not_accepted") {
    voice(say("refused"), { tone: "warn" });
  } else {
    // Gone, off, no longer listed, a right taken away: the reads say what is left to draw.
    void sharedQueryClient?.invalidateQueries({ queryKey: REMOTE_KEY });
  }
  askAgain(deviceId);
}

function drop(verb: Pending["verb"]): void {
  clearTimeout(timers.get(`answer:${verb}`));
  onTrue.delete(verb);
  const pending = { ...state.pending };
  delete pending[verb];
  write({ pending });
}

/** Holds a command out until the television shows it, or five seconds pass. */
function hold(pending: Pending, deviceId: number, retry: () => void, then?: () => void, voice: Voice = tell): void {
  write({ pending: { ...state.pending, [pending.verb]: pending }, message: null });
  if (then) onTrue.set(pending.verb, then);
  later(`answer:${pending.verb}`, ANSWER_MS, () => {
    drop(pending.verb);
    write({ target: null });
    voice(say("notAnswered"), { tone: "warn", actText: say("retry"), act: "retry", run: retry }, ANSWER_MS * 2);
  });
}

async function issue(
  deviceId: number, path: "commands" | "play" | "queue", body: unknown, verb: Pending["verb"], retry: () => void,
  voice: Voice = tell,
): Promise<boolean> {
  try {
    await send("POST", `${REMOTE_KEY[0]}/${deviceId}/${path}`, body);
    for (const ms of ASKED_AGAIN_MS) later(`again:${verb}:${ms}`, ms, () => askAgain(deviceId));
    return true;
  } catch (failure) {
    drop(verb);
    write({ target: null });
    refusedWith(failure, verb, deviceId, retry, voice);
    return false;
  }
}

/** Where the reader was, so a wrong move is undone. */
export type Before = { at: number };

/**
 * Sends one command.
 *
 * @param remote What the person was looking at.
 * @param verb The command.
 * @param fields Its value or the queue's place.
 * @param before Where the medium was, for the moves that can be undone.
 * @param then Said once the television shows it.
 */
export function command(
  remote: Remote, verb: Verb, fields: { value?: number; item?: string } = {}, before?: Before, then?: () => void,
): void {
  const deviceId = remote.device.id;
  if (state.pending[verb]) return;
  if (lost()) return tell(say("notSent"), { tone: "danger" });
  const now = remote.now;
  const retry = () => {
    const read = stillOn(remote);
    if (read) command(read, verb, fields, before, then);
  };
  if (verb === "stop") stopAsked.add(deviceId);
  let true_ = then;
  if (before && now && remote.played && (verb === "next" || verb === "previous" || verb === "jump")) {
    const was = { played: remote.played, item: now.item, at: before.at };
    true_ = () => offerBack(deviceId, was);
  }
  hold({ verb, item: now?.item, value: fields.value }, deviceId, retry, true_);
  // THE STATE IS EXPECTED BY PLAY AND PAUSE ALONE: another remote's pause would refuse a -10 for nothing.
  const expects = {
    item: now?.item ?? null,
    ...(verb === "play" || verb === "pause" ? { state: now?.state ?? null } : {}),
  };
  void issue(deviceId, "commands", { verb, ...fields, expects }, verb, retry);
}

/** The request that starts one item again where it was. */
function againAt(played: Played, positionMs: number, replaces: string | null): PlayRequest | null {
  if (!played.medium) return null;
  const film = played.kind === "movie";
  return {
    medium: played.medium, kind: film ? "movie" : "show", scope: film ? "film" : "episode",
    ...(film ? {} : { season: played.season ?? null, episode: played.episode ?? null }),
    positionMs: Math.round(positionMs), ...(replaces ? { replaces } : {}),
  };
}

/** « Back to S02E05, 21:14 », for twenty seconds. */
function offerBack(deviceId: number, was: { played: Played; at: number }): void {
  const read = lastRead.get(deviceId);
  const request = againAt(was.played, was.at, read?.now?.item ?? null);
  const code = codeOf(read?.played?.season, read?.played?.episode);
  const words = was.played.kind === "movie" ? say("backToFilm")
    : say("backToEpisode", { code: codeOf(was.played.season, was.played.episode), time: placeOf(was.at) });
  tell(code ? say("launched", { code }) : say("started"), request
    ? { actText: words, act: "back", run: () => play(deviceId, request, describe(was.played), true) }
    : {}, UNDO_MS);
}

/** What a medium is called while it starts. */
export const describe = (played: Played): { title: string; sub?: string; poster?: string | null } => ({
  title: titleOf(played), sub: codeOf(played.season, played.episode) || undefined, poster: played.still ?? played.poster,
});

/**
 * Starts something on a television.
 *
 * @param deviceId The television.
 * @param request What, and what it may replace.
 * @param shown What is drawn while it starts.
 * @param quiet Without the plate's word once it plays.
 * @param said What the plate says once it plays, instead of « there it goes ».
 */
export function play(
  deviceId: number, request: PlayRequest, shown: { title: string; sub?: string; poster?: string | null },
  quiet = false, said?: string,
): void {
  if (lost()) return tell(say("notSent"), { tone: "danger" });
  const before = lastRead.get(deviceId);
  const from = before?.now?.item ?? null;
  chooseDevice(deviceId);
  if (request.medium && shown.title) {
    const entry: Recent = {
      provider: request.medium.provider, id: request.medium.providerId, kind: request.kind,
      title: shown.title, poster: shown.poster,
    };
    const recent = [entry, ...state.recent.filter((one) => one.provider !== entry.provider || one.id !== entry.id)]
      .slice(0, RECENT_MOST);
    keep(RECENT_KEY, recent);
    write({ recent });
  }
  const ended = { ...state.ended };
  delete ended[deviceId];
  write({ ended, starting: { deviceId, ...shown, from, stuck: false, request } });
  later("starting", STUCK_MS, () => {
    if (state.starting) write({ starting: { ...state.starting, stuck: true } });
  });
  const undo = before?.now && before.played && !quiet
    ? { played: before.played, at: before.now.positionMs } : null;
  startedThen.set(deviceId, () => {
    if (undo) {
      const back = againAt(undo.played, undo.at, lastRead.get(deviceId)?.now?.item ?? null);
      const words = undo.played.kind === "movie" ? say("backToFilm")
        : say("backToEpisode", { code: codeOf(undo.played.season, undo.played.episode), time: placeOf(undo.at) });
      tell(said ?? say("started"), back
        ? { actText: words, act: "back", run: () => play(deviceId, back, describe(undo.played), true) } : {}, UNDO_MS);
    } else if (said) tell(said);
  });
  void (async () => {
    try {
      await send("POST", `${REMOTE_KEY[0]}/${deviceId}/play`, request);
      for (const ms of ASKED_AGAIN_MS) later(`again:play:${ms}`, ms, () => askAgain(deviceId));
    } catch (failure) {
      clearTimeout(timers.get("starting"));
      write({ starting: null });
      refusedWith(failure, "play", deviceId, () => play(deviceId, request, shown, quiet, said));
    }
  })();
}

/** Gives up a start the television never made. */
export function cancelStart(): void {
  clearTimeout(timers.get("starting"));
  write({ starting: null });
}

/**
 * Changes the queue, from the version the person was looking at.
 *
 * @param remote What they were looking at.
 * @param act The change.
 * @param fields The place, the medium, the order.
 * @param then Said once the queue shows it.
 * @param voice What says a refusal.
 */
export function queueAct(
  remote: Remote, act: QueueRequest["act"], fields: Partial<QueueRequest> = {}, then?: () => void,
  voice: Voice = tell,
): void {
  const deviceId = remote.device.id;
  const version = remote.queue?.version ?? 0;
  if (state.pending.queue) return;
  if (lost()) return voice(say("notSent"), { tone: "danger" });
  const retry = () => {
    const read = stillOn(remote);
    // A queue that changed may already show the act: made again, it would add twice or shuffle back.
    if (read && read.queue?.version !== remote.queue?.version) voice(say("moved"));
    else if (read) queueAct(read, act, fields, then, voice);
  };
  hold({ verb: "queue", item: remote.now?.item, version }, deviceId, retry, then, voice);
  void issue(deviceId, "queue", { act, ...fields, expectsVersion: version }, "queue", retry, voice);
}

/** The order of what follows now, to put it back. */
export const followingItems = (remote: Remote): string[] => {
  const items = remote.queue?.items ?? [];
  const here = items.findIndex((one) => one.item === remote.now?.item);
  return items.slice(here + 1).map((one) => one.item);
};

/**
 * One tap of -10 or +30: the taps add up under the thumb and leave as one seek once it rests.
 *
 * @param remote What the person is looking at.
 * @param step Milliseconds, negative backwards.
 * @param at The place now.
 */
export function jump(remote: Remote, step: number, at: number): void {
  const length = remote.now?.durationMs;
  if (!length) return;
  if (lost()) return tell(say("notSent"), { tone: "danger" });
  const item = remote.now?.item ?? null;
  const same = state.jumps !== null && gathered === item;
  gathered = item;
  const jumps = added(same ? state.jumps : null, step, same ? state.target ?? at : at);
  const target = landing(jumps, length);
  write({ jumps, target });
  const withSubtitles = jumps.sum < 0 && remote.controls.includes("subtitles")
    && !remote.subtitles.some((track) => track.selected) && remote.subtitles.length > 0;
  tell(
    jumps.sum === 0 ? say("samePlace")
      : say(jumps.sum < 0 ? "rewound" : "advanced", { length: spokenOf(Math.abs(jumps.sum) / 1000) }),
    withSubtitles ? { act: "subtitles", actText: say("withSubtitles"), run: () => passage(remote, jumps.from) } : {},
    SAID_MS,
  );
  later("gather", GATHER_MS, () => {
    write({ jumps: null });
    const read = stillOn(remote);
    if (read) command(read, "seek", { value: Math.round(target) });
    // The words of the jump stay while the seek is out.
  });
}

/** The first subtitles, for the passage just gone back over, then off again. */
export function passage(remote: Remote, until: number): void {
  const track = remote.subtitles[0];
  if (!track) return;
  passages.set(remote.device.id, until + 2_000);
  command(remote, "subtitles", { value: track.id }, undefined, () => tell(say("passage")));
}

/** A seek from the bar, a chapter or the credits, with the way back for eight seconds. */
export function seekTo(remote: Remote, to: number, at: number, words: string): void {
  write({ target: to });
  command(remote, "seek", { value: Math.round(to) }, undefined, () => tell(words, {
    act: "backAt", actText: say("backAt", { time: placeOf(at) }),
    run: () => {
      const read = stillOn(remote);
      if (read) seekTo(read, at, to, say("at", { time: placeOf(at) }));
    },
  }, CHAPTER_UNDO_MS));
}

/**
 * Takes what a television says now: settles the commands out, tells what another remote did, and remembers what
 * stopped.
 *
 * @param deviceId The television.
 * @param remote What was read.
 */
export function observe(deviceId: number, remote: Remote): void {
  const before = lastRead.get(deviceId);
  lastRead.set(deviceId, remote);
  for (const pending of Object.values(state.pending)) {
    if (!pending || !answered(pending, remote)) continue;
    const then = onTrue.get(pending.verb);
    drop(pending.verb);
    if (pending.verb === "seek") write({ target: null });
    if (pending.verb === "pause" || pending.verb === "play") globalThis.navigator?.vibrate?.(12);
    then?.();
  }
  const { starting } = state;
  if (starting?.deviceId === deviceId && remote.now && remote.now.item !== starting.from) {
    clearTimeout(timers.get("starting"));
    write({ starting: null });
    startedThen.get(deviceId)?.();
    startedThen.delete(deviceId);
  }
  if (before?.now && before.played && !remote.now && !state.starting) {
    const by = stopAsked.has(deviceId) || remote.lastAct?.verb === "stop" ? "stop" : "end";
    write({ ended: { ...state.ended, [deviceId]: { played: before.played, positionMs: before.now.positionMs, by } } });
    stopAsked.delete(deviceId);
  }
  if (remote.now && state.ended[deviceId]) {
    const ended = { ...state.ended };
    delete ended[deviceId];
    write({ ended });
  }
  const until = passages.get(deviceId);
  if (until !== undefined && remote.now && remote.now.positionMs > until && remote.subtitles.some((track) => track.selected)) {
    passages.delete(deviceId);
    command(remote, "subtitles", { value: 0 });
  }
  const act = remote.lastAct;
  if (before && act && !act.mine && act.at !== before.lastAct?.at) {
    tell(say(act.verb === "pause" ? "otherPause" : act.verb === "play" ? "otherPlay" : "otherChange"));
  }
}
