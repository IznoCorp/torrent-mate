// « Chercher une autre version »: the search the answer started is said and followed, or why none started and when one will.
//
// WHAT MAKES THIS NON-VACUOUS. The verb is the one the tap registry holds, the events are the stream's, and what the
// journey serves changes only once its files are gone: a watch that answers from the tap alone fails every case.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

type Action = { run?: () => Promise<void> };

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, element?: HTMLElement) => unknown>(),
  toasts: [] as string[],
  dialogs: [] as { actions: { run?: () => Promise<void> }[] }[],
  card: undefined as unknown,
  search: undefined as unknown,
  nextSearch: null as string | null,
  reads: [] as string[],
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => unknown) => world.verbs.set(name, run) }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => world.toasts.push(message) },
  panel: { redraw: () => undefined, close: () => undefined },
  dialog: { open: (asked: { actions: Action[] }) => world.dialogs.push(asked) },
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  sharedQueryClient: undefined,
  isRequestFailure: () => false,
  send: async () => ({ queued: false, runUid: "tunnel-run" }),
  read: async (address: string) => {
    world.reads.push(address);
    if (address === "/api/v1/acquisition/status") return { nextSearch: world.nextSearch, runState: "settled", searchCounts: {
      available: 1, waiting: 0, waitingTried: 0, waitingRemoved: 0, unverified: 0, unverifiedNoSeeders: 0,
      unverifiedKeyRefused: 0, unverifiedNotAsked: 0, unverifiedSilent: 0, unverifiedPartly: 0, unverifiedFailed: 0, grabbed: 1 } };
    return [{ rung: "identified", state: "done", blocks: [{ reason: "step_error", since: 5, resumedAt: 6, ...(world.search ? { search: world.search } : {}) }] }];
  },
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: (id: string, verb?: string) => `/journeys/${id}/${verb ?? ""}`,
  servedCardOfJourney: async () => world.card,
}));

import { announce, resetCursor } from "../../lib/relay-events";
import { askedOutcomes, forgetAskedOutcomes } from "../../lib/asked-outcomes";
import { installAudioVerbs } from "./audio-verbs";
import { resumeAskedOutcomes } from "./plex-check-watch";

const TITLE = "An Invented Show";
const client = { refetchQueries: async () => undefined } as never;
const settle = () => vi.advanceTimersByTimeAsync(0);
const words = (key: string, facts?: Record<string, unknown>) => i18next.t(key, facts);
const found = () => `${words("verbs.acquisition.searchDone", { title: TITLE, count: 1, found: 1 })} ${words("verbs.acquisition.searchTaken", { count: 1 })}`;

/** The card stopped on its question, or on another stop dated later. */
const stopped = (since: number, code = "step.verify.audio_missing") => ({
  title: TITLE, journeyId: "j-1", ids: { tvdb: 41 }, failedStep: "verify", failedReason: { code, params: { name: TITLE } },
  ladder: [{ rung: "identified", state: "blocked", reason: "step_error", resumes: "hand", at: 2, blockedSince: since }],
});
/** The same card on its way: the pack's other episodes. */
const onItsWay = () => ({ title: TITLE, journeyId: "j-1", ids: { tvdb: 41 }, ladder: [{ rung: "shelved", state: "now", at: 7 }] });

/** Confirms « Chercher une autre version », the journey going on as the server takes it. */
async function replace(): Promise<void> {
  await world.verbs.get("audio-replace")?.(TITLE, { dataset: { journeyId: "j-1" } } as unknown as HTMLElement);
  const sent = world.dialogs[0].actions[0].run?.();
  await settle();
  world.card = onItsWay();
  await sent;
}

/** An event of the stream, and the time the reads it starts take. */
async function hear(type: string, id: string): Promise<void> {
  announce({ id, type, data: {} });
  await settle();
}

beforeEach(async () => {
  vi.useFakeTimers();
  Object.assign(world, { card: stopped(5), search: undefined, nextSearch: null });
  for (const list of [world.toasts, world.dialogs, world.reads]) list.length = 0;
  forgetAskedOutcomes();
  resetCursor();
  await i18next.changeLanguage("fr");
  installAudioVerbs(client);
});

afterEach(() => vi.useRealTimers());

describe("« Chercher une autre version »", () => {
  it("says its search is queued once the files are gone, then what it did, as « Chercher maintenant » does", async () => {
    await replace();
    expect(world.toasts).toEqual([words("verbs.audio.replaceAsked")]);

    Object.assign(world, { card: undefined, search: { runUid: "run-9", refused: null } });
    await hear("TunnelDone", "1-1");
    expect(world.toasts.at(-1)).toBe(words("verbs.acquisition.searchQueued", { title: TITLE }));
    expect(askedOutcomes()).toMatchObject({ "run-9": { kind: "search", title: TITLE } });

    await vi.advanceTimersByTimeAsync(10_000);
    expect(world.toasts.at(-1)).toBe(found());
    expect(askedOutcomes()).toEqual({});
  });

  it("says it while the pack's other episodes are still on their way", async () => {
    await replace();
    world.search = { runUid: "run-9", refused: null };
    await hear("TunnelProgressed", "1-1");
    expect(world.toasts.at(-1)).toBe(words("verbs.acquisition.searchQueued", { title: TITLE }));
  });

  it.each(["follow.paused", "follow.not_released"])("says why none started, in words that say when one will: %s", async (refused) => {
    await replace();
    Object.assign(world, { card: undefined, search: { runUid: null, refused }, nextSearch: "2026-12-30T03:40:00+01:00" });
    await hear("TunnelDone", "1-1");
    expect(world.toasts.at(-1)).toBe(words("verbs.audio.searchNotStarted", { title: TITLE, why: words(`refusals.${refused}`) }));
    expect(world.reads).not.toContain("/api/v1/acquisition/status");
  });

  it("says when the next search runs where the cause does not, and that none is planned where none is", async () => {
    for (const [nextSearch, said] of [["2099-12-30T03:40:00+01:00", "Prochaine recherche automatique"], // french-ok: the rendered words
      [null, words("verbs.audio.searchUnplanned")]] as const) {
      Object.assign(world, { card: stopped(5), search: undefined, nextSearch });
      world.dialogs.length = 0;
      await replace();
      Object.assign(world, { card: undefined, search: { runUid: null, refused: "internal" } });
      await hear("TunnelDone", nextSearch === null ? "1-2" : "1-1");
      await vi.advanceTimersByTimeAsync(6_000);
      expect(world.toasts.at(-1)).toContain(said);
      expect(world.toasts.at(-1)).toContain(words("refusals.internal"));
    }
  });

  it("says where the journey stopped again, no search asked", async () => {
    await replace();
    world.card = stopped(9, "step.dispatch.failed");
    await hear("TunnelBlocked", "1-1");
    expect(world.toasts).toHaveLength(2);
    expect(world.toasts[1]).toContain(TITLE);
    expect(askedOutcomes()).toEqual({});
  });

  it("is said on arrival when the page was loaded again meanwhile", async () => {
    await replace();
    Object.assign(world, { card: undefined, search: { runUid: "run-9", refused: null } });
    world.toasts.length = 0;
    // The page that watched is gone: only what is kept on the device knows of the answer.
    resumeAskedOutcomes(client);
    await settle();
    expect(world.toasts).toEqual([words("verbs.acquisition.searchQueued", { title: TITLE })]);
  });

  it("says nothing of a search where the journey was abandoned before one was asked", async () => {
    await replace();
    world.card = undefined;
    await hear("TunnelClosed", "1-1");
    expect(world.toasts).toHaveLength(1);
    expect(askedOutcomes()).toEqual({});
  });
});
