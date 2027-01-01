// WHAT THE REMOTE DRAWS, derived from what the server answers, and nothing drawn here: its five buttons from
// `controls` alone, the one message line by its priority, whether a command sent was answered by the television
// (« taken, then true »), and how quick taps add up into one jump.
import i18next from "i18next";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { endHourOf, restOf } from "./remote-time";

type Verb = Schemas["RemoteVerb"];
type Now = Schemas["RemoteNow"];
type Kind = "movie" | "episode";

const say = (key: string, values: Record<string, string | number> = {}): string =>
  i18next.t(`screens.playback.remote.${key}`, values);

/** One button: drawn and live, drawn and off, or not drawn, its place kept. */
export type Button = "ready" | "disabled" | "absent";

/** The five buttons, the middle one saying what it does. */
export type Transport = { previous: Button; back: Button; main: "play" | "pause" | "absent"; forward: Button; next: Button };

/** A chapter of what plays, as the remote reads it. */
export type Chapter = Schemas["RemoteChapter"];

/** How far into a chapter « previous » still means the one before it, not its own start. */
const RESTART_SLACK_MS = 6_000;

/** The chapter a place stands in. */
export const chapterIndex = (chapters: readonly Chapter[], at: number): number =>
  Math.max(0, chapters.filter((one) => one.startMs <= at).length - 1);

/**
 * Where a chapter button leads.
 *
 * @param chapters The film's chapters, in order.
 * @param at The place now, milliseconds.
 * @param way Forward, or back: to the start of this chapter, or of the one before just after it began.
 * @returns The place, or null where there is none further.
 */
export function chapterTarget(chapters: readonly Chapter[], at: number, way: "previous" | "next"): number | null {
  const here = chapterIndex(chapters, at);
  if (way === "next") return chapters[here + 1]?.startMs ?? null;
  const start = chapters[here]?.startMs ?? 0;
  return at - start > RESTART_SLACK_MS ? start : chapters[Math.max(0, here - 1)]?.startMs ?? null;
}

/**
 * The five buttons.
 *
 * @param controls What the server says the device takes: nothing else is drawn.
 * @param now What the device plays.
 * @param kind A film has no neighbouring episode: its ends hold its chapters, or stay empty.
 * @param chapters The film's chapters.
 * @returns Each button's state.
 */
export function transportOf(controls: readonly Verb[], now: Now, kind: Kind, chapters: readonly Chapter[] = []): Transport {
  const has = (verb: Verb) => controls.includes(verb);
  // AT AN END THE BUTTON IS DISABLED, NOT REMOVED.
  const neighbour = (verb: "previous" | "next"): Button => {
    if (kind === "episode") return has(verb) ? "ready" : "disabled";
    if (!chapters.length || !has("seek")) return "absent";
    return chapterTarget(chapters, now.positionMs, verb) === null ? "disabled" : "ready";
  };
  const jump: Button = has("seek") ? "ready" : "absent";
  const toggle = now.state === "paused" ? "play" : "pause";
  return {
    previous: neighbour("previous"), back: jump, main: has(toggle) ? toggle : "absent", forward: jump,
    next: neighbour("next"),
  };
}

/** What the plate says after an act or a refusal: its words, and at most one act that answers them. */
export type Message = { text: string; tone?: "warn" | "danger"; act?: string; actText?: string };

/** What the one message line is read from. */
export type LineState = {
  connected: boolean;
  message: Message | null;
  now: Now | undefined;
  kind: Kind;
  /** Something follows on the device. */
  followed: boolean;
  /** The server keeps « stop after this one ». */
  canStopAfter: boolean;
  stopAfter: boolean;
  intro: { startMs: number; endMs: number } | null;
  canSeek: boolean;
  /** The place now, milliseconds. */
  at: number;
  /** The instant now, epoch milliseconds. */
  clock: number;
};

/** The line drawn. */
export type Line = Message & {
  kind: "net" | "message" | "buffering" | "ending" | "intro" | "time" | "none";
  seconds?: number;
};

/** The last seconds of an episode, counted down. */
const ENDING_MS = 20_000;

/**
 * The one message line, by priority: the connection, the last act or refusal, loading, the last twenty seconds, the
 * opening credits, else the end and what is left.
 *
 * @param state What it is read from.
 * @returns The line.
 */
export function lineOf(state: LineState): Line {
  if (!state.connected) return { kind: "net", tone: "danger", text: say("line.lost") };
  if (state.message) return { kind: "message", ...state.message };
  const { now, at } = state;
  if (!now) return { kind: "none", text: "" };
  if (now.state === "buffering") return { kind: "buffering", text: say("line.buffering") };
  const left = now.durationMs == null ? null : Math.max(0, now.durationMs - at);
  if (left === null) return { kind: "none", text: "" };
  if (state.kind === "episode" && left <= ENDING_MS && now.state === "playing") {
    if (state.stopAfter || !state.followed) return { kind: "ending", text: say("line.lastOne") };
    const seconds = Math.ceil(left / 1000);
    return {
      kind: "ending", seconds, text: say("line.next", { seconds }),
      ...(state.canStopAfter ? { act: "stopAfter", actText: say("line.stopThere") } : {}),
    };
  }
  const { intro } = state;
  if (intro && state.canSeek && at >= intro.startMs && at < intro.endMs) {
    return { kind: "intro", text: say("line.intro"), act: "skip", actText: say("line.skipIntro") };
  }
  const rest = restOf(left / 1000);
  return {
    kind: "time",
    text: now.state === "paused" ? say("line.paused", { rest })
      : say("line.ends", { hour: endHourOf(state.clock, left / 1000), rest }),
  };
}

/** What stands beside the television's name: always two short lines where there are two. */
export function sideOf({ connected, state, now, at, clock, starting, stuck = false }: {
  connected: boolean;
  state: Remote["state"];
  now: Now | undefined;
  at: number;
  clock: number;
  starting: boolean;
  stuck?: boolean;
}): { first: string; second?: string; tone?: "danger" } {
  if (!connected) return { first: say("side.lost"), second: say("side.lostMore"), tone: "danger" };
  if (state === "silent") return { first: say("side.silent") };
  if (stuck) return { first: say("side.stuck") };
  if (starting) return { first: say("side.starting") };
  if (!now) return { first: say("side.idle") };
  if (now.state === "buffering") return { first: say("side.buffering") };
  if (now.durationMs == null) return { first: say(now.state === "paused" ? "side.paused" : "side.playing") };
  const left = Math.max(0, now.durationMs - at) / 1000;
  return {
    first: now.state === "paused" ? say("side.paused") : say("side.ends", { hour: endHourOf(clock, left) }),
    second: say("side.rest", { rest: restOf(left) }),
  };
}

/** A command out, and what the device has to say for it to be true. */
export type Pending = {
  verb: Verb | "queue";
  /** The item the person was looking at. */
  item?: string;
  /** Milliseconds, a volume, a track's id. */
  value?: number;
  /** The queue's version the person was looking at. */
  version?: number;
};

/** How far from the place asked a seek is still the one that landed: the medium plays on meanwhile. */
const LANDED_MS = 5_000;

/**
 * Whether the device's state shows a command done.
 *
 * @param pending The command out.
 * @param remote What the server says now.
 * @returns True once it does.
 */
export function answered(pending: Pending, remote: Remote): boolean {
  const { now } = remote;
  const chosen = (tracks: Remote["audio"]) => tracks.find((track) => track.selected)?.id ?? 0;
  switch (pending.verb) {
    case "stop": return !now;
    case "play": return now?.state === "playing";
    case "pause": return now?.state === "paused";
    case "seek": return now != null && Math.abs(now.positionMs - (pending.value ?? 0)) < LANDED_MS;
    case "next":
    case "previous":
    case "jump": return now != null && now.item !== pending.item;
    case "audio": return chosen(remote.audio) === pending.value;
    case "subtitles": return chosen(remote.subtitles) === pending.value;
    case "volume": return remote.volume === pending.value;
    case "queue": return remote.queue?.version !== pending.version;
  }
}

/** Taps not yet sent: where the first one left from, and what they add up to. */
export type Jumps = { from: number; sum: number };

/**
 * One more tap.
 *
 * @param jumps Those already waiting, or null.
 * @param step Milliseconds, negative backwards.
 * @param at The place now, kept only for the first tap.
 * @returns The taps waiting.
 */
export const added = (jumps: Jumps | null, step: number, at: number): Jumps =>
  jumps ? { from: jumps.from, sum: jumps.sum + step } : { from: at, sum: step };

/**
 * Where the taps land: within the medium, never on its very end.
 *
 * @param jumps The taps waiting.
 * @param length The medium's length, milliseconds.
 * @returns The place.
 */
export const landing = (jumps: Jumps, length: number): number =>
  Math.max(0, Math.min(length - 3_000, jumps.from + jumps.sum));
