// « Abandonner » on a folder Plex shows no item for: a confirmation naming the medium, then the
// abandon of THAT card's journey, said done, held, refused or failed.
//
// WHAT MAKES THIS NON-VACUOUS. The tap is run as the registry runs it and the confirming action as the
// dialog runs it. Two cards share the title, the first closed on another tunnel: a verb that took the
// first card of the title would abandon a journey the operator did not tap.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { QueueCard } from "../../lib/engine-queue";

const FOLDER = "Star Trek: Strange New Worlds (2022)";

/** A card of the same title on another tunnel, served first: no Plex check waits on it. */
const closed = { title: FOLDER, journeyId: "tunnel-closed" } as unknown as QueueCard;
/** The card tapped: Plex shows no item for its folder. */
const notFound = {
  title: FOLDER, journeyId: "tunnel-1", plexMatch: { title: "Star Trek: Strange New Worlds", found: false, ids: null },
} as unknown as QueueCard;

/** The card tapped, stopped on what is neither a film nor a show. */
const stray = (fields: Record<string, unknown>) => ({
  title: FOLDER, journeyId: "tunnel-1", mediaId: "aaaaaaaaaaaaaaaa", acquisitionId: null,
  failedReason: { code: "step.not_a_medium", params: { name: FOLDER, directory: "098-AUTRES" } }, ...fields,
}) as unknown as QueueCard;

const verbs = new Map<string, (value: string, element?: HTMLElement) => void>();
const opened: DialogDescriptor[] = [];
const said: string[] = [];
const sent: string[] = [];
const invalidated: unknown[] = [];
let left = 0;
let served: QueueCard[] = [];
let refusal: unknown = null;
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    if (refusal !== null) throw refusal;
    return answer;
  },
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: { getQueriesData: () => [[[], { blocked: served }]] },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  bridge: { back: () => void (left += 1) },
  icons: {},
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element?: HTMLElement) => void) => void verbs.set(name, run),
}));
vi.mock("../../lib/queue", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../lib/queue")>();
  return {
    REPLAY_REFRESHES: real.REPLAY_REFRESHES,
    queueNow: () => ({ settled: [] }),
    journeyAddress: real.journeyAddress,
    // Among the cards served, the one of that key: only the reading of the answer is replaced.
    servedCardOfJourney: async (journeyId: string) => served.find((card) => card.journeyId === journeyId),
  };
});

const { installPlexVerbs } = await import("./plex-verbs");

const settle = () => new Promise((done) => setTimeout(done, 20));
const say = (key: string) => i18next.t(`verbs.acquisition.plexAbandon.${key}`, { title: FOLDER });

/** The element the tap lands on: the foot of the card tapped, carrying its own journey (served-state P1). */
const foot = { dataset: { journeyId: "tunnel-1" } } as unknown as HTMLElement;

/** Taps the verb, then runs the action that confirms it, as the dialog's button does. */
async function confirm(): Promise<void> {
  verbs.get("plex-abandon")?.(FOLDER, foot);
  opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
  await settle();
}

/** Taps « Abandonner » on a card whose folder stays where it is, then confirms it. */
async function confirmInPlace(): Promise<void> {
  verbs.get("lost-abandon")?.(FOLDER, foot);
  opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
  await settle();
}

/** The screen the tap is made on. */
function standingOn(pathname: string): void {
  vi.stubGlobal("location", { pathname });
}

describe("abandoning a folder Plex shows no item for", () => {
  beforeEach(() => {
    opened.length = 0;
    said.length = 0;
    sent.length = 0;
    invalidated.length = 0;
    left = 0;
    served = [closed, notFound];
    refusal = null;
    answer = { ok: true };
    standingOn("/acquisition");
    installPlexVerbs({ invalidateQueries: async (filters: unknown) => void invalidated.push(filters) } as never);
  });
  afterEach(() => void vi.unstubAllGlobals());

  it("opens a confirmation naming the medium, and sends nothing until it is confirmed", async () => {
    verbs.get("plex-abandon")?.(FOLDER, foot);
    await settle();
    expect(opened).toHaveLength(1);
    expect(opened[0].heading).toContain(FOLDER);
    expect(JSON.stringify(opened[0].body)).toContain(FOLDER);
    expect(opened[0].actions.some((action) => action.dismiss === true)).toBe(true);
    expect(sent).toEqual([]);
  });

  it("abandons the journey of the card Plex shows nothing for, never another of the same title", async () => {
    await confirm();
    expect(sent).toEqual(["POST /api/v1/acquisition/journeys/tunnel-1/abandon"]);
    expect(said).toEqual([say("done")]);
    expect(invalidated).toEqual([
      { queryKey: ["/api/v1/acquisition/to-handle"] }, { queryKey: ["/api/v1/staging/media"] },
    ]);
  });

  it("sends nothing and says so when no card of it waits on Plex any more", async () => {
    served = [closed];
    await confirm();
    expect(sent).toEqual([]);
    // ITS OWN WORDS: nothing was asked of the network, so nothing says it did not answer.
    expect(said).toEqual([say("gone")]);
    expect(said[0]).not.toBe(say("failed"));
  });

  it("reads the queue and the staging area again when the outbox replays an abandon", async () => {
    await confirm();
    const written = sent[0].replace("POST ", "");
    const { REPLAY_REFRESHES } = await import("../../lib/queue");
    expect(REPLAY_REFRESHES.filter((entry) => entry.write.test(written)).flatMap((entry) => entry.lists))
      .toEqual(["/api/v1/acquisition/to-handle", "/api/v1/staging/media"]);
  });

  it("ends the journey of what is neither a film nor a show, and says so", async () => {
    served = [closed, stray({})];
    await confirmInPlace();
    expect(sent).toEqual(["POST /api/v1/acquisition/journeys/tunnel-1/abandon"]);
    expect(said).toEqual([i18next.t("verbs.acquisition.lostAbandon.done", { title: FOLDER })]);
  });

  it("ends no journey whose release a request brought in a folder: that one is set aside", async () => {
    served = [stray({ acquisitionId: "wanted-7" })];
    await confirmInPlace();
    expect(sent).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.lostAbandon.gone", { title: FOLDER })]);
  });

  it("says another release is searched when a follow asked for the one given up, and only then", async () => {
    const further = i18next.t("verbs.acquisition.abandon.bodyFollow");
    served = [stray({ mediaId: null, acquisitionId: "wanted-7", requester: { via: "follow" } })];
    verbs.get("lost-abandon")?.(FOLDER, foot);
    expect(JSON.stringify(opened[0].body)).toContain(further);
    served = [stray({})];
    verbs.get("lost-abandon")?.(FOLDER, foot);
    expect(JSON.stringify(opened[1].body)).not.toContain(further);
    // The replacement of a film the library holds ends with its release: nothing else is searched.
    served = [stray({ mediaId: null, acquisitionId: "wanted-7", requester: { via: "follow" }, replacing: true })];
    verbs.get("lost-abandon")?.(FOLDER, foot);
    expect(JSON.stringify(opened[2].body)).not.toContain(further);
  });

  it("leaves the medium's own resolution screen once the journey is abandoned", async () => {
    standingOn(`/resolution/${encodeURIComponent(FOLDER)}`);
    await confirm();
    expect(left).toBe(1);
  });

  it("stays where it is when the tap was not on that screen", async () => {
    await confirm();
    expect(left).toBe(0);
    standingOn(`/resolution/${encodeURIComponent("Another folder")}`);
    opened.length = 0;
    await confirm();
    expect(left).toBe(0);
  });

  for (const [end, arrange, words] of [
    ["refused", () => (refusal = { status: 409, title: "not abandonable" }), "refused"],
    ["held by the outbox", () => (answer = Symbol.for("test-held")), "held"],
    ["unanswered", () => (refusal = new TypeError("network down")), "failed"],
  ] as const) {
    it(`when ${end}, says it, ${words === "failed" ? "reads again (it may have arrived)" : "reads nothing again"} and stays on the screen`, async () => {
      standingOn(`/resolution/${encodeURIComponent(FOLDER)}`);
      arrange();
      await confirm();
      expect(said).toEqual([say(words)]);
      // A NEVER-HELD WRITE WITH NO ANSWER may still have been delivered: what is read is read again.
      if (words === "failed") expect(invalidated.length).toBeGreaterThan(0);
      else expect(invalidated).toEqual([]);
      expect(left).toBe(0);
    });
  }
});
