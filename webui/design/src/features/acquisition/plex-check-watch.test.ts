// « Revérifier » and « Corriger » on a card Plex disagrees with: the outcome is said whenever it comes.
//
// WHAT MAKES THIS NON-VACUOUS. The verbs are the ones the tap registry holds, over a queue the test controls and the
// stream's own events. The check may last a quarter of an hour: a watch that ends at two minutes fails the late
// cases, and one that reads a card gone as a success fails the abandoned one.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, element?: HTMLElement) => unknown>(),
  toasts: [] as string[],
  card: undefined as unknown,
  ladder: [] as { rung: string; state: string }[],
  refetched: 0,
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => unknown) => world.verbs.set(name, run) }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => world.toasts.push(message.replace(/\u00a0/g, " ")) },
  panel: { redraw: () => undefined },
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: () => false,
  send: async () => ({ queued: false, runUid: null }),
  read: async () => world.ladder,
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: (id: string, verb?: string) => `/journeys/${id}/${verb ?? ""}`,
  servedCardOfJourney: async () => world.card,
  queueNow: () => ({ settled: world.card === undefined ? [] : [world.card] }),
}));

import { announce, resetCursor } from "../../lib/relay-events";
import { installJourneyVerbs } from "./journey-verbs";
import { forgetAskedOutcomes } from "../../lib/asked-outcomes";
import { resumeAskedOutcomes } from "./plex-check-watch";
import { installPlexVerbs } from "./plex-verbs";

const client = {
  refetchQueries: async () => void (world.refetched += 1),
  invalidateQueries: async () => undefined,
} as never;
const settle = () => vi.advanceTimersByTimeAsync(0);

/** The card stopped on another film of its title. */
const stopped = (since: number): Partial<QueueCard> => ({
  title: "Rebelle", journeyId: "j-1", ids: { tmdb: 1 },
  plexMatch: { title: "Rebelle", ids: { tmdb: 2 }, year: 1998, heldYear: 2012 },
  ladder: [{ rung: "shelved", state: "done", at: 1 },
    { rung: "verified", state: "blocked", reason: "plex_match", resumes: "hand", at: 2, blockedSince: since }],
});
/** The same card, its check under way. */
const checking = (): Partial<QueueCard> => ({
  title: "Rebelle", journeyId: "j-1", ids: { tmdb: 1 }, plexCheck: { since: 1, until: 2 },
  ladder: [{ rung: "shelved", state: "done", at: 1 }, { rung: "verified", state: "waiting", at: 2 }],
});

/** Taps one act of the card, and lets the server take it: the check is under way. */
async function tap(verb: string): Promise<void> {
  const asked = world.verbs.get(verb)?.("Rebelle.2012.FRENCH.1080p", { dataset: { journeyId: "j-1" } } as unknown as HTMLElement);
  await settle();
  world.card = checking();
  await asked;
}

/** The page's storage, which outlives it. */
const storage = new Map<string, string>();

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => void storage.set(key, value),
  });
  forgetAskedOutcomes();
  resetCursor();
  world.toasts.length = 0;
  world.refetched = 0;
  world.card = stopped(1_000);
  world.ladder = [];
  await i18next.changeLanguage("fr");
  installJourneyVerbs(client);
  installPlexVerbs(client);
});
afterEach(async () => {
  world.card = undefined;
  await vi.advanceTimersByTimeAsync(121_000);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe.each(["journey-requeue", "plex-correct"])("the outcome of a Plex check asked by %s", (verb) => {
  it("is said when the check stops again, however late", async () => {
    await tap(verb);
    await vi.advanceTimersByTimeAsync(14 * 60_000);
    world.card = stopped(2_000);
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();

    expect(world.toasts.at(-1)).toBe(
      "« Rebelle » : la vérification Plex s'est arrêtée. Plex l'a reconnu comme « Rebelle » de 1998, pas comme celui de 2012."); // french-ok: rendered
  });

  it("is said when Plex agrees", async () => {
    await tap(verb);
    world.card = undefined;
    world.ladder = [{ rung: "verified", state: "done" }];
    announce({ id: "1-0", type: "TunnelDone", data: {} });
    await settle();

    expect(world.toasts.at(-1)).toBe("Vérification Plex terminée : Plex a bien reconnu « Rebelle »."); // french-ok: rendered
  });

  it("is said without the event that brings it", async () => {
    await tap(verb);
    world.card = undefined;
    world.ladder = [{ rung: "verified", state: "done" }];
    await vi.advanceTimersByTimeAsync(121_000);

    expect(world.toasts.at(-1)).toBe("Vérification Plex terminée : Plex a bien reconnu « Rebelle »."); // french-ok: rendered
  });

  it("is no success for a journey that ended without it", async () => {
    await tap(verb);
    const said = world.toasts.length;
    world.card = undefined;
    world.ladder = [{ rung: "verified", state: "pending" }];
    announce({ id: "1-0", type: "TunnelClosed", data: {} });
    await settle();

    expect(world.toasts).toHaveLength(said);
  });

  it("is not said by another journey's ending", async () => {
    await tap(verb);
    const said = world.toasts.length;
    announce({ id: "1-0", type: "TunnelDone", data: {} });
    await settle();

    expect(world.toasts).toHaveLength(said);
  });
});

describe("« Revérifier »", () => {
  it("says at the tap that the check is asked, by the card's title, and reads the queue again", async () => {
    await tap("journey-requeue");

    expect(world.toasts).toEqual([
      "Vérification demandée à Plex pour « Rebelle » : sa carte est dans « En cours » jusqu'à la réponse."]); // french-ok: rendered
    expect(world.refetched).toBeGreaterThan(0);
  });
});

/** Ends the watches of the page and loads it again: what the device keeps is all that is left. */
async function reload(meanwhile: () => void = () => undefined): Promise<void> {
  const kept = new Map(storage);
  const card = world.card;
  world.card = undefined;
  world.ladder = [];
  await vi.advanceTimersByTimeAsync(121_000);
  world.card = card;
  kept.forEach((value, key) => storage.set(key, value));
  world.toasts.length = 0;
  meanwhile();
  resumeAskedOutcomes(client);
  await settle();
}

describe.each(["journey-requeue", "plex-correct"])("a page loaded again during the check %s asked", (verb) => {
  it("says nothing on arrival while the check goes on, then its outcome, once", async () => {
    await tap(verb);
    await reload();
    expect(world.toasts).toEqual([]);

    world.card = undefined;
    world.ladder = [{ rung: "verified", state: "done" }];
    announce({ id: "1-0", type: "TunnelDone", data: {} });
    await settle();
    expect(world.toasts).toEqual(["Vérification Plex terminée : Plex a bien reconnu « Rebelle »."]); // french-ok: rendered
    await reload(() => (world.ladder = [{ rung: "verified", state: "done" }]));

    expect(storage.get("tm-asked-plex-checks")).toBe("{}");
    expect(world.toasts).toEqual([]);
  });

  it("says on arrival the outcome that came while it was closed", async () => {
    await tap(verb);
    await reload(() => (world.card = stopped(2_000)));

    expect(world.toasts).toEqual([
      "« Rebelle » : la vérification Plex s'est arrêtée. Plex l'a reconnu comme « Rebelle » de 1998, pas comme celui de 2012."]); // french-ok: rendered
  });
});

it("says the outcome to a page that is seen, never to a hidden one", async () => {
  const listeners = new Set<() => void>();
  const page = { visibilityState: "hidden",
    addEventListener: (_: string, listener: () => void) => void listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => void listeners.delete(listener) };
  await tap("journey-requeue");
  const said = world.toasts.length;
  vi.stubGlobal("document", page);
  world.card = undefined;
  world.ladder = [{ rung: "verified", state: "done" }];
  announce({ id: "1-0", type: "TunnelDone", data: {} });
  await settle();
  expect(world.toasts).toHaveLength(said);

  page.visibilityState = "visible";
  listeners.forEach((listener) => listener());
  expect(world.toasts).toHaveLength(said + 1);
});
