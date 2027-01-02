// A command is taken, then true: nothing is pretended, nothing is kept for later, and what the television answers
// — refused, no answer, moved by another remote — is said once with at most one act.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import type { Remote } from "../../lib/contract-schemas";
import { heldWrites, installSharedQueryClient } from "../../lib/query-client";
import { command, forgetRemote, jump, observe, play, queueAct, remoteState, resetRemoteSession, seekTo } from "./remote-session";
import { addAfter } from "./remote-start";

const REMOTE: Remote = {
  device: { id: 1, name: "Télé du salon", kind: "television" }, state: "ready",
  controls: ["play", "pause", "stop", "seek", "next", "previous", "jump", "audio", "subtitles"],
  audio: [{ id: 1, label: "Français", selected: true }], subtitles: [{ id: 1, label: "Français", selected: false }],
  now: {
    item: "q1", state: "playing", positionMs: 1_274_000, durationMs: 3_002_000,
  },
  played: { kind: "episode", showTitle: "Les Veilleurs de brume", season: 2, episode: 5, medium: { provider: "tvdb", providerId: "990101" } },
  queue: { version: 3, items: [], shuffled: false, mayShuffle: true, stopAfter: false, editable: true },
  chapters: [], markers: [],
};
const with_ = (now: Partial<NonNullable<Remote["now"]>>): Remote => ({ ...REMOTE, now: { ...REMOTE.now!, ...now } });

let sent: { url: string; body: Record<string, unknown> }[] = [];
let answer: () => Response | Promise<Response>;
const ok = () => new Response(JSON.stringify({ taken: true }), { status: 200 });
const refusal = (status: number, code: string) => () =>
  new Response(JSON.stringify({ status, title: "refused", detail: "x", code }), { status });

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  vi.useFakeTimers();
  sent = [];
  answer = ok;
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    sent.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : {} });
    return answer();
  });
  installSharedQueryClient(new QueryClient());
  resetRemoteSession();
  observe(1, REMOTE);
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

const settle = () => vi.advanceTimersByTimeAsync(0);

describe("a command", () => {
  it("is pending until the television's state shows it, and is sent once", async () => {
    command(REMOTE, "pause");
    command(REMOTE, "pause");
    await settle();
    expect(sent.filter((one) => one.url.endsWith("/commands"))).toHaveLength(1);
    expect(sent[0].body).toEqual({ verb: "pause", expects: { item: "q1", state: "playing" } });
    expect(remoteState().pending.pause).toBeDefined();
    observe(1, with_({ state: "paused" }));
    expect(remoteState().pending.pause).toBeUndefined();
  });

  it("carries no expected state on a seek, which another remote's pause must not refuse", async () => {
    command(REMOTE, "seek", { value: 1_300_000 });
    await settle();
    expect(sent[0].body).toEqual({ verb: "seek", value: 1_300_000, expects: { item: "q1" } });
  });

  it("says « no answer » after five seconds, with « retry »", async () => {
    command(REMOTE, "pause");
    await vi.advanceTimersByTimeAsync(4_900);
    expect(remoteState().message).toBeNull();
    await vi.advanceTimersByTimeAsync(200);
    expect(remoteState().message).toMatchObject({ tone: "warn", actText: "Réessayer" });
    expect(remoteState().pending.pause).toBeUndefined();
    remoteState().message!.run!();
    await settle();
    expect(sent.filter((one) => one.url.endsWith("/commands"))).toHaveLength(2);
  });

  it("says a refusal, a television that did not answer, and a play that moved", async () => {
    answer = refusal(409, "remote.not_accepted");
    command(REMOTE, "pause");
    await settle();
    expect(remoteState().message?.text).toBe("La télé a refusé la commande. Rien n'a changé.");
    answer = refusal(503, "remote.no_answer");
    command(REMOTE, "pause");
    await settle();
    expect(remoteState().message?.text).toBe("La télé n'a pas répondu. Rien n'a changé ici.");
    answer = refusal(409, "remote.moved");
    command(REMOTE, "next");
    await settle();
    expect(remoteState().message?.text).toContain("un seul épisode a été passé");
  });

  it("is never kept for later: a network that does not answer is said, and nothing is held", async () => {
    answer = () => Promise.reject(new TypeError("offline"));
    command(REMOTE, "pause");
    await settle();
    expect(heldWrites()).toBe(0);
    expect(remoteState().message?.text).toBe("Connexion perdue avant la réponse. Regardez la télé.");
    expect(remoteState().pending.pause).toBeUndefined();
  });

  it("says what another remote did, naming nobody", () => {
    observe(1, { ...with_({ state: "paused" }), lastAct: { verb: "pause", mine: false, at: 50 } });
    expect(remoteState().message?.text).toBe("Mis en pause depuis un autre téléphone.");
  });

  it("says nothing of an act that is the reader's own, nor of what was there at the first read", () => {
    resetRemoteSession();
    observe(1, { ...REMOTE, lastAct: { verb: "pause", mine: false, at: 50 } });
    observe(1, { ...REMOTE, lastAct: { verb: "pause", mine: true, at: 60 } });
    expect(remoteState().message).toBeNull();
  });
});

describe("the jumps", () => {
  it("add up under the thumb and leave as one seek", async () => {
    jump(REMOTE, -10_000, 1_274_000);
    await vi.advanceTimersByTimeAsync(200);
    jump(REMOTE, -10_000, 1_274_200);
    await vi.advanceTimersByTimeAsync(200);
    jump(REMOTE, -10_000, 1_274_400);
    expect(remoteState().message).toMatchObject({ text: "Recul de 30 s", actText: "Avec sous-titres" });
    expect(remoteState().target).toBe(1_244_000);
    expect(sent).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(420);
    expect(sent.map((one) => [one.body.verb, one.body.value])).toEqual([["seek", 1_244_000]]);
  });
});

describe("an act is on what the person saw, never on what plays since", () => {
  const MOVED = () => i18next.t("screens.playback.remote.msg.moved");
  const commands = () => sent.filter((one) => /\/(commands|queue)$/.test(one.url));

  it.each(["stop", "next", "pause"] as const)("a « %s » is not tried again on the next item", async (verb) => {
    command(REMOTE, verb);
    await vi.advanceTimersByTimeAsync(5_100);
    const { run } = remoteState().message!;
    observe(1, with_({ item: "q2", positionMs: 0 }));
    run!();
    await settle();
    expect(commands()).toHaveLength(1);
    expect(remoteState().message?.text).toBe(MOVED());
  });

  it("a change of the queue is not tried again on a queue that changed", async () => {
    queueAct(REMOTE, "shuffle");
    await vi.advanceTimersByTimeAsync(5_100);
    const { run } = remoteState().message!;
    observe(1, { ...REMOTE, queue: { ...REMOTE.queue!, version: 4 } });
    run!();
    await settle();
    expect(commands()).toHaveLength(1);
    expect(remoteState().message?.text).toBe(MOVED());
  });

  it("the jumps gathered on one item do not land in the next", async () => {
    jump(REMOTE, -10_000, 2_990_000);
    observe(1, with_({ item: "q2", positionMs: 0 }));
    await vi.advanceTimersByTimeAsync(420);
    expect(commands()).toHaveLength(0);
    expect(remoteState()).toMatchObject({ jumps: null, target: null });
    expect(remoteState().message?.text).toBe(MOVED());
  });

  it("a tap on the next item starts its own jump", async () => {
    jump(REMOTE, -10_000, 2_990_000);
    const next = with_({ item: "q2", positionMs: 60_000 });
    observe(1, next);
    jump(next, 30_000, 60_000);
    await vi.advanceTimersByTimeAsync(420);
    expect(commands().map((one) => one.body)).toEqual([{ verb: "seek", value: 90_000, expects: { item: "q2" } }]);
  });

  it("« back to 21:14 » goes back in no other item", async () => {
    seekTo(REMOTE, 600_000, 1_274_000, "À 10:00.");
    await settle();
    observe(1, with_({ positionMs: 600_000 }));
    const { run } = remoteState().message!;
    observe(1, with_({ item: "q2", positionMs: 0 }));
    run!();
    await settle();
    expect(commands()).toHaveLength(1);
    expect(remoteState().message?.text).toBe(MOVED());
  });
});

describe("what an account leaves on this device", () => {
  it("is not the titles it started: the next one signed in sees none", async () => {
    const box = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => box.get(key) ?? null, setItem: (key: string, value: string) => void box.set(key, value),
      removeItem: (key: string) => void box.delete(key),
    });
    play(1, { medium: { provider: "tmdb", providerId: "990201" }, kind: "movie", scope: "film" }, { title: "Minuit à Port-Clair" });
    await settle();
    expect(remoteState().recent).toHaveLength(1);
    forgetRemote();
    expect(remoteState()).toMatchObject({ recent: [], starting: null, ended: {} });
    resetRemoteSession();
    expect(remoteState().recent).toEqual([]);
  });
});

describe("« play next »", () => {
  const medium = { provider: "tvdb" as const, providerId: "990101" };

  it("sends no show without its episode, which the server takes for a film", async () => {
    addAfter(REMOTE, { request: { medium, kind: "show", scope: "next" }, title: "Les Veilleurs de brume" });
    await settle();
    expect(sent).toHaveLength(0);
    expect(remoteState().message?.text).toBe(i18next.t("refusals.remote.episode_needed"));
  });

  it("says what was added once the queue shows it, and a medium Plex does not hold", async () => {
    const offer = { request: { medium, kind: "show" as const, scope: "next" as const, season: 2, episode: 6 }, title: "Les Veilleurs de brume" };
    addAfter(REMOTE, offer);
    await settle();
    observe(1, { ...REMOTE, queue: { ...REMOTE.queue!, version: 4 } });
    expect(remoteState().message?.text).toBe(i18next.t("screens.playback.remote.msg.addedNext", { title: offer.title, device: "Télé du salon" }));
    answer = refusal(404, "media.not_found");
    addAfter(REMOTE, offer);
    await settle();
    expect(remoteState().message?.text).toBe(i18next.t("refusals.media.not_found"));
  });
});

describe("undo rather than confirm", () => {
  it("offers to go back where one was for twenty seconds after a next", async () => {
    command(REMOTE, "next", {}, { at: 1_274_000 });
    await settle();
    observe(1, { ...with_({ item: "q2", positionMs: 0 }), played: { ...REMOTE.played!, episode: 6 } });
    expect(remoteState().message).toMatchObject({ text: "S02E06 lancé", actText: "Revenir à S02E05, 21:14" });
    remoteState().message!.run!();
    await settle();
    expect(sent.at(-1)!.url).toMatch(/\/play$/);
    expect(sent.at(-1)!.body).toMatchObject({
      kind: "show", scope: "episode", season: 2, episode: 5, positionMs: 1_274_000, replaces: "q2",
      medium: { provider: "tvdb", providerId: "990101" },
    });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(remoteState().message).toBeNull();
  });
});

describe("a start", () => {
  it("names what it starts until the television plays it, and says when it has not begun", async () => {
    answer = () => new Response(JSON.stringify({ taken: true }), { status: 202 });
    play(1, { medium: { provider: "tmdb", providerId: "990201" }, kind: "movie", scope: "film" }, { title: "Minuit à Port-Clair" });
    await settle();
    expect(remoteState().starting).toMatchObject({ deviceId: 1, title: "Minuit à Port-Clair", stuck: false });
    await vi.advanceTimersByTimeAsync(12_000);
    expect(remoteState().starting?.stuck).toBe(true);
    observe(1, with_({ item: "q9" }));
    expect(remoteState().starting).toBeNull();
  });
});

describe("the queue", () => {
  it("is changed from the version the person was looking at", async () => {
    queueAct(REMOTE, "remove", { item: "q3" });
    await settle();
    expect(sent[0].url).toMatch(/\/queue$/);
    expect(sent[0].body).toEqual({ act: "remove", item: "q3", expectsVersion: 3 });
  });
});
