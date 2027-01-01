// What the remote draws from what the server answers: its five buttons, its one message line, whether a command was
// answered by the television, and how quick taps add up.
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { added, answered, chapterTarget, landing, lineOf, sideOf, transportOf, type LineState, type Pending } from "./remote-model";

beforeEach(async () => { await i18next.changeLanguage("fr"); });

const NOW: Schemas["RemoteNow"] = { item: "q1", state: "playing", positionMs: 1_274_000, durationMs: 3_120_000 };
const VERBS: Schemas["RemoteVerb"][] = ["play", "pause", "stop", "seek", "next", "previous", "jump", "audio", "subtitles"];
const REMOTE: Remote = {
  device: { id: 1, name: "Apple TV du salon", kind: "appleTv" }, state: "ready", controls: VERBS,
  audio: [{ id: 1, label: "Français", selected: true }, { id: 2, label: "Anglais", selected: false }],
  subtitles: [{ id: 1, label: "Français", selected: false }], now: NOW, chapters: [], markers: [],
};

describe("the five buttons", () => {
  it("draws all of them for an episode a television commands fully", () => {
    expect(transportOf(VERBS, NOW, "episode")).toEqual(
      { previous: "ready", back: "ready", main: "pause", forward: "ready", next: "ready" });
  });

  it("draws the main button as « play » when paused", () => {
    expect(transportOf(VERBS, { ...NOW, state: "paused" }, "episode").main).toBe("play");
  });

  it("disables a neighbour the server does not offer, never removes it", () => {
    const drawn = transportOf(VERBS.filter((verb) => verb !== "next"), NOW, "episode");
    expect(drawn.next).toBe("disabled");
    expect(drawn.previous).toBe("ready");
  });

  it("leaves a film's two ends empty without chapters, and no jumps without seek", () => {
    const drawn = transportOf(["play", "pause", "stop"], NOW, "movie");
    expect(drawn).toEqual({ previous: "absent", back: "absent", main: "pause", forward: "absent", next: "absent" });
  });

  it("steps a film's chapters at its two ends, the last one leading nowhere", () => {
    const chapters = [{ startMs: 0 }, { startMs: 600_000 }, { startMs: 1_200_000 }];
    expect(transportOf(VERBS, NOW, "movie", chapters)).toMatchObject({ previous: "ready", next: "disabled" });
    expect(transportOf(VERBS, { ...NOW, positionMs: 100_000 }, "movie", chapters).next).toBe("ready");
    expect(transportOf(["play", "pause"], NOW, "movie", chapters).next).toBe("absent");
    expect(chapterTarget(chapters, 700_000, "next")).toBe(1_200_000);
    expect(chapterTarget(chapters, 700_000, "previous")).toBe(600_000);
    expect(chapterTarget(chapters, 602_000, "previous")).toBe(0);
  });

  it("draws no main button where neither play nor pause is offered", () => {
    expect(transportOf(["stop"], NOW, "movie").main).toBe("absent");
  });
});

const BASE: LineState = {
  connected: true, message: null, now: NOW, kind: "episode", followed: true, canStopAfter: false, stopAfter: false,
  intro: null, canSeek: true, at: 1_274_000, clock: new Date(2027, 0, 1, 21, 11, 30).getTime(),
};

describe("the one message line", () => {
  it("says the connection first, over everything", () => {
    const line = lineOf({ ...BASE, connected: false, message: { text: "x", tone: "warn" } });
    expect(line).toMatchObject({ kind: "net", tone: "danger" });
    expect(line.text).toContain("Connexion perdue");
  });

  it("then the last act or refusal, with its one button", () => {
    const line = lineOf({ ...BASE, message: { text: "Recul de 10 s", act: "replaySubtitles", actText: "Avec sous-titres" } });
    expect(line).toMatchObject({ kind: "message", text: "Recul de 10 s", act: "replaySubtitles" });
  });

  it("then loading, then the last twenty seconds, then the intro, else the end", () => {
    expect(lineOf({ ...BASE, now: { ...NOW, state: "buffering" } }).kind).toBe("buffering");
    const last = lineOf({ ...BASE, at: 3_108_000 });
    expect(last).toMatchObject({ kind: "ending", seconds: 12 });
    expect(last.text).toBe("Épisode suivant dans 12 s");
    expect(lineOf({ ...BASE, intro: { startMs: 1_200_000, endMs: 1_300_000 } })).toMatchObject({ kind: "intro", act: "skip" });
    expect(lineOf(BASE)).toMatchObject({ kind: "time", text: "Fin à 21 h 42 · reste 31 min" });
    expect(lineOf({ ...BASE, now: { ...NOW, state: "paused" } }).text).toBe("En pause · reste 31 min");
  });

  it("offers « stop there » only where the server keeps that act, and says what ends", () => {
    expect(lineOf({ ...BASE, at: 3_108_000 }).act).toBeUndefined();
    expect(lineOf({ ...BASE, at: 3_108_000, canStopAfter: true }).act).toBe("stopAfter");
    expect(lineOf({ ...BASE, at: 3_108_000, followed: false }).text).toBe("S'arrête à la fin de cet épisode.");
    expect(lineOf({ ...BASE, at: 3_108_000, kind: "movie" }).kind).toBe("time");
  });

  it("offers no « skip » where the device cannot seek", () => {
    expect(lineOf({ ...BASE, intro: { startMs: 1_200_000, endMs: 1_300_000 }, canSeek: false }).kind).toBe("time");
  });
});

describe("the words beside the television's name", () => {
  it("says the end and the time left on two lines, or the state", () => {
    const clock = BASE.clock;
    expect(sideOf({ connected: true, state: "ready", now: NOW, at: 1_274_000, clock, starting: false }))
      .toEqual({ first: "Fin à 21 h 42", second: "reste 31 min" });
    expect(sideOf({ connected: true, state: "ready", now: { ...NOW, state: "paused" }, at: 1_274_000, clock, starting: false }))
      .toEqual({ first: "En pause", second: "reste 31 min" });
    expect(sideOf({ connected: false, state: "ready", now: NOW, at: 0, clock, starting: false }).first).toBe("Connexion");
    expect(sideOf({ connected: true, state: "silent", now: undefined, at: 0, clock, starting: false }).first).toBe("Injoignable");
    expect(sideOf({ connected: true, state: "ready", now: undefined, at: 0, clock, starting: false }).first).toBe("Rien ne joue");
    expect(sideOf({ connected: true, state: "ready", now: undefined, at: 0, clock, starting: true }).first).toBe("Démarrage…");
  });
});

describe("taken, then true", () => {
  const pending = (verb: Pending["verb"], more: Partial<Pending> = {}): Pending => ({ verb, item: "q1", ...more });

  it("is answered only once the television's state shows it", () => {
    expect(answered(pending("pause"), REMOTE)).toBe(false);
    expect(answered(pending("pause"), { ...REMOTE, now: { ...NOW, state: "paused" } })).toBe(true);
    expect(answered(pending("play"), REMOTE)).toBe(true);
    expect(answered(pending("next"), REMOTE)).toBe(false);
    expect(answered(pending("next"), { ...REMOTE, now: { ...NOW, item: "q2" } })).toBe(true);
    expect(answered(pending("audio", { value: 2 }), REMOTE)).toBe(false);
    expect(answered(pending("audio", { value: 1 }), REMOTE)).toBe(true);
    expect(answered(pending("subtitles", { value: 0 }), REMOTE)).toBe(true);
    expect(answered(pending("subtitles", { value: 1 }), REMOTE)).toBe(false);
    expect(answered(pending("stop"), REMOTE)).toBe(false);
    expect(answered(pending("stop"), { ...REMOTE, now: undefined })).toBe(true);
    expect(answered(pending("seek", { value: 1_300_000 }), REMOTE)).toBe(false);
    expect(answered(pending("seek", { value: 1_300_000 }), { ...REMOTE, now: { ...NOW, positionMs: 1_303_000 } })).toBe(true);
    expect(answered(pending("volume", { value: 40 }), { ...REMOTE, volume: 40 })).toBe(true);
    expect(answered(pending("jump"), { ...REMOTE, now: { ...NOW, item: "q4" } })).toBe(true);
  });
});

describe("quick taps add up", () => {
  it("makes one jump of three taps, from where the first one left", () => {
    let jumps = added(null, -10_000, 1_000_000);
    jumps = added(jumps, -10_000, 1_002_000);
    jumps = added(jumps, -10_000, 1_004_000);
    expect(jumps).toEqual({ from: 1_000_000, sum: -30_000 });
    expect(landing(jumps, 3_000_000)).toBe(970_000);
  });

  it("never lands before the start nor past three seconds from the end", () => {
    expect(landing({ from: 5_000, sum: -10_000 }, 100_000)).toBe(0);
    expect(landing({ from: 90_000, sum: 30_000 }, 100_000)).toBe(97_000);
  });
});
