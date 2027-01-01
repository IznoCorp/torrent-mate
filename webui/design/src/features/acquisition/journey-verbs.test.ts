// « Relancer l'étape », through its verb: a step that blocks again says so (row 529, D6).
//
// WHAT MAKES THIS NON-VACUOUS. `journey-reblock.test.ts` proves the watch; this proves the verb starts it. The
// verb is the one the tap registry holds, driven by the stream's own `TunnelBlocked` through `announce`, with the
// queue's re-read answering what the test serves: delete the `watchForReblock(...)` call in `journey-verbs.ts`
// and the first case goes red; a watch that reads the stream for any block and not the card's own date fails the
// third.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, element?: HTMLElement) => void>(),
  toasts: [] as string[],
  card: null as { title: string; closure: null; blockedSince: number | null;
    failedReason?: { code: string; params: Record<string, string> };
    failedStep?: string; plexMatch?: { title: string }; rung?: string; reason?: string } | null,
  sendFails: false,
  refusal: undefined as unknown,
  queued: false,
  ladder: [] as { rung: string; state: string }[],
  settled: [] as object[],
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => void) => world.verbs.set(name, run) }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => world.toasts.push(message) },
  panel: { redraw: () => undefined },
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  read: async () => world.ladder,
  send: async () => {
    if (world.refusal !== undefined) throw world.refusal;
    if (world.sendFails) throw new Error("refused");
    return { queued: world.queued, runUid: null };
  },
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: (id: string, verb: string) => `/journeys/${id}/${verb}`,
  servedCardOfJourney: async () => (world.card === null ? undefined : { ...world.card, ladder: [{ rung: world.card.rung ?? "identified", state: "blocked", reason: world.card.reason ?? "step_error", blockedSince: world.card.blockedSince }] }),
}));
vi.mock("./todo-order", () => ({
  stoppedAt: (card: { ladder: { blockedSince: number | null }[] }) => card.ladder[0].blockedSince,
  stoppedRung: (card: { ladder: unknown[] }) => card.ladder[0],
}));

import { announce, resetCursor } from "../../lib/relay-events";
import { askedOutcomes, forgetAskedOutcomes } from "../../lib/asked-outcomes";
import { installJourneyVerbs } from "./journey-verbs";
import { resumeAskedOutcomes } from "./plex-check-watch";

const client = { refetchQueries: async () => undefined, fetchQuery: async () => ({ settled: world.settled }) } as never;
const settle = () => vi.advanceTimersByTimeAsync(0);
const again = () => i18next.t("verbs.journey.blockedAgain", { title: "Env100.Proof.S04" });

beforeEach(async () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-21T12:00:00Z"));
  resetCursor();
  forgetAskedOutcomes();
  world.toasts.length = 0;
  world.settled = [];
  world.sendFails = false;
  world.refusal = undefined;
  world.queued = false;
  world.card = { title: "Env100.Proof.S04", closure: null, blockedSince: 1_000 };
  await i18next.changeLanguage("fr");
  installJourneyVerbs(client);
});
afterEach(async () => {
  // The watches a case started end once their card is gone, so none listens in the next.
  world.card = null;
  world.ladder = [];
  await vi.advanceTimersByTimeAsync(121_000);
  vi.useRealTimers();
});

/** Runs « Relancer l'étape » and lets the ask settle. */
async function requeue(): Promise<void> {
  // THE ACT CARRIES ITS CARD'S OWN JOURNEY beside the verb (served-state P1): the tap's element holds it.
  world.verbs.get("journey-requeue")?.("Env100.Proof.S04", { dataset: { journeyId: "j-1" } } as unknown as HTMLElement);
  await settle();
}

describe("the requeue verb", () => {
  it("names no running pipeline: what holds the ask back may be a pause or a held folder", async () => {
    world.queued = true;
    await requeue();
    expect(world.toasts).toEqual(["Relance demandée : elle partira dès que le pipeline sera disponible."]); // french-ok: rendered
  });

  it("says the step blocked again when the card's block is dated after the ask", async () => {
    await requeue();
    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3 };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts).toContain(again());
  });

  it("says why it blocked again, and what to do, where the card serves the reason", async () => {
    await requeue();
    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3,
      failedReason: { code: "step.scrape.nfo_failed", params: { name: "Heat (1995)", errorClass: "PermissionError", cause: "denied" } } };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts.at(-1)?.replace(/\u00a0/g, " ")).toBe(
      "« Env100.Proof.S04 » a échoué de nouveau à la même étape : fiche non écrite, le disque refuse l'écriture ; vérifiez-le, puis relancez."); // french-ok: rendered
  });

  // NAMED BY ITS CARD AS IT IS NOW: the card relaunched named the release, the one drawn beside the message the show.
  // THE STEP RELAUNCHED PASSED and a later one stopped: « a échoué de nouveau à la même étape » was false.
  it("says the step it stopped at, and why, when it is another than the one relaunched", async () => {
    await requeue();
    world.card = { title: "Maid", closure: null, blockedSince: Math.floor(Date.now() / 1000) + 3,
      rung: "verified", reason: "plex_match", plexMatch: { title: "The Virtues" } };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts.at(-1)?.replace(/\u00a0/g, " ")).toBe(
      "« Maid » s'est arrêté à l'étape « vérification dans Plex ». Plex l'a reconnu comme « The Virtues », pas comme ce titre."); // french-ok: rendered
  });

  it("says what the step waits for, when it stopped there for another cause than a failure", async () => {
    await requeue();
    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3, reason: "identity_pending" };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts.at(-1)?.replace(/\u00a0/g, " ")).toBe(
      "« Env100.Proof.S04 » s'est arrêté à l'étape « identification ». L'identification attend votre choix."); // french-ok: rendered
  });

  it("says nothing when the card is blocked with the block it had", async () => {
    await requeue();
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts).not.toContain(again());
  });

  it("says nothing of an older block when the card carried no date at the ask", async () => {
    world.card = { ...world.card!, blockedSince: null };
    await requeue();
    world.card = { ...world.card!, blockedSince: 1_000 };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts).not.toContain(again());
  });

  it("says only the refusal, and watches nothing, when the ask fails", async () => {
    world.sendFails = true;
    await requeue();
    world.sendFails = false;
    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3 };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts).toEqual([i18next.t("verbs.journey.requeueRefused")]);
  });

  it("says why when the server gave its reason", async () => {
    world.refusal = { status: 409, code: "journey.filed", params: {} };
    await requeue();
    expect(world.toasts).toEqual([i18next.t("refusals.journey.filed")]);
  });

  // SILENCE AFTER A RELAUNCH that worked read as one that had not.
  it("says it went through to the end, however late", async () => {
    await requeue();
    await vi.advanceTimersByTimeAsync(20 * 60_000);
    world.card = null;
    world.ladder = [{ rung: "verified", state: "done" }];
    announce({ id: "1-0", type: "TunnelDone", data: {} });
    await settle();
    expect(world.toasts.slice(1).map((one) => one.replace(/\u00a0/g, " "))).toEqual([
      "« Env100.Proof.S04 » est allé jusqu'au bout : rangé, et bien reconnu par Plex."]); // french-ok: rendered
  });

  it("claims no success for a journey abandoned meanwhile", async () => {
    await requeue();
    world.card = null;
    world.ladder = [{ rung: "verified", state: "pending" }];
    announce({ id: "1-0", type: "TunnelClosed", data: {} });
    await settle();
    expect(world.toasts).toHaveLength(1);
  });

  it("says it once for two asks of the same journey", async () => {
    await requeue();
    await requeue();
    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3 };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts.filter((one) => one === again())).toHaveLength(1);
  });
});

// Dev, 2026-12-29: « Relancer », the page loaded again, and its outcome said nowhere.
describe("a page loaded again after a relaunch", () => {
  const plain = () => world.toasts.map((one) => one.replace(/\u00a0/g, " "));

  /** Loads the page again: its watches are gone, and what the device keeps is left. */
  async function reload(): Promise<void> {
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => kept.get(key) ?? null, setItem: (key: string, value: string) => void kept.set(key, value) });
    world.toasts.length = 0;
    resumeAskedOutcomes(client);
    await settle();
  }
  const kept = new Map<string, string>();
  beforeEach(() => {
    kept.clear();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => kept.get(key) ?? null, setItem: (key: string, value: string) => void kept.set(key, value) });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("says it went through while the page was closed, once", async () => {
    await requeue();
    world.card = null;
    world.ladder = [{ rung: "verified", state: "done" }];
    await reload();
    expect(plain()).toEqual(["« Env100.Proof.S04 » est allé jusqu'au bout : rangé, et bien reconnu par Plex."]); // french-ok: rendered
    await reload();
    expect(plain()).toEqual([]);
  });

  // Dev, 2026-12-29: « « The Virtues » est allé jusqu'au bout… » of a show that had become « Maid ».
  it.each([
    ["the medium it was identified as", { title: "Maid", provider: "tvdb", id: 394082 }, "Maid"],
    ["it was, when the new one's title was never kept", { title: "TVDB 394082", provider: "tvdb", id: 394082 }, "Env100.Proof.S04"],
  ])("names it at the end as %s", async (_as, choice, title) => {
    await requeue();
    world.card = null;
    world.ladder = [{ rung: "verified", state: "done" }];
    const [journeyId] = Object.keys(askedOutcomes());
    world.settled = [{ journeyId: "another", choice: { title: "Other", provider: "tvdb", id: 1 } }, { journeyId, choice }];
    await reload();
    expect(plain()).toEqual([`« ${title} » est allé jusqu'au bout : rangé, et bien reconnu par Plex.`]); // french-ok: rendered
  });

  it("waits for an outcome that has not come, and tells the same stop from another", async () => {
    await requeue();
    await reload();
    expect(plain()).toEqual([]);

    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3 };
    announce({ id: "1-0", type: "TunnelBlocked", data: {} });
    await settle();
    expect(world.toasts).toEqual([again()]);
  });

  it("says the step it stopped at, when it is another than the one relaunched", async () => {
    await requeue();
    world.card = { ...world.card!, blockedSince: Math.floor(Date.now() / 1000) + 3, reason: "identity_pending" };
    await reload();
    expect(plain()).toEqual([
      "« Env100.Proof.S04 » s'est arrêté à l'étape « identification ». L'identification attend votre choix."]); // french-ok: rendered
  });

  it("leaves each of two outcomes the time to be read", async () => {
    await requeue();
    world.verbs.get("journey-requeue")?.("Other", { dataset: { journeyId: "j-2" } } as unknown as HTMLElement);
    await settle();
    world.card = null;
    world.ladder = [{ rung: "verified", state: "done" }];
    await reload();
    expect(world.toasts).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(world.toasts).toHaveLength(2);
  });
});
