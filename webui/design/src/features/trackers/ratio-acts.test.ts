// RWK's acts: what is asked before anything is written, that each is said taken and never fired twice, and that the
// outcome said is the server's.
//
// WHAT MAKES THIS NON-VACUOUS. Every write is a promise the test holds open: a mode written before its confirmation,
// a second tap that sends again, or a take said done while the server refused it fails here.
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import "../../lib/unit-words";
import PASS from "../../mocks/seeds/ratio-pass.json";
import type { Schemas } from "../../lib/contract-schemas";
import { sizeOf } from "../../lib/byte-size";
import { trackerName } from "../../lib/tracker-name";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (value: string, element: never) => unknown>(),
  said: [] as string[],
  sent: [] as { call: string; body: unknown }[],
  answers: [] as ((value: unknown) => void)[],
  failures: [] as ((reason: unknown) => void)[],
  dialogs: [] as { heading: string; body: { runs: { text: string }[] }[]; actions: { text: string; run?: () => unknown }[] }[],
  mode: "off",
  pass: null as unknown,
  onRefresh: null as (() => void) | null,
}));

vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, act: (value: string, element: never) => unknown) => void world.verbs.set(name, act),
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const held = (key: string): unknown => {
    if (key.endsWith("/ratio-keeper/pass")) return world.pass;
    if (key.endsWith("/ratio-keeper")) {
      return { mode: world.mode, trackers: [{ name: "c411", enabled: false, batch: 10, takenToday: 0 }] };
    }
    if (key.endsWith("/trackers")) return [{ name: "c411", releaseRatio: 1.1 }];
    return [{
      settings: [
        { file: "watch_seed", key: "rwk.mode" },
        { file: "watch_seed", key: "rwk.trackers.c411.enabled" },
        { file: "tracker", key: "tracker.providers.c411.economy.min_seed_time", type: "duration", raw: "72h" },
      ],
      files: [{ name: "watch_seed", digest: "d1" }],
    }];
  };
  return {
    ...(await importOriginal<typeof import("../../lib/query-client")>()),
    send: (method: string, address: string, body: unknown) => {
      world.sent.push({ call: `${method} ${address}`, body });
      return new Promise((resolve, reject) => {
        world.answers.push(resolve);
        world.failures.push(reject);
      });
    },
    read: async (address: string) => held(address),
    sharedQueryClient: {
      invalidateQueries: async () => world.onRefresh?.(),
      ensureQueryData: async ({ queryKey }: { queryKey: string[] }) => held(queryKey[0]),
      fetchQuery: async ({ queryKey }: { queryKey: string[] }) => held(queryKey[0]),
      getQueryData: (queryKey: string[]) => held(queryKey[0]),
    },
  };
});
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: {
    show: (said: { message: string }) => void world.said.push(said.message),
    hide: () => undefined,
    read: () => ({ message: null, shown: false, edge: "bottom" }),
  },
  dialog: { open: (descriptor: never) => void world.dialogs.push(descriptor) },
}));

await import("./ratio-verbs");
const { settledTake } = await import("./ratio-verbs");

const say = (key: string, values: Record<string, unknown> = {}): string => i18next.t(`screens.rwk.${key}`, values);
const tap = (verb: string, value = ""): void => void world.verbs.get(verb)!(value, { textContent: "" } as never);
const settle = async (): Promise<void> => void await new Promise((done) => setTimeout(done, 0));

beforeAll(async () => { await i18next.changeLanguage("fr"); });
beforeEach(() => {
  world.said.length = 0;
  world.sent.length = 0;
  world.answers.length = 0;
  world.failures.length = 0;
  world.dialogs.length = 0;
  world.mode = "off";
  world.onRefresh = null;
  world.pass = { pendingRunUid: null, pendingCandidateId: null, last: structuredClone(PASS) };
});

const answer = async (value: unknown): Promise<void> => {
  world.answers.splice(0).forEach((resolve) => resolve(value));
  await settle();
};

describe("the mode", () => {
  it.each([["trial", "confirmTrial"], ["on", "confirmOn"]])("asks before writing %s", async (mode, words) => {
    tap("rwk-mode", mode);
    await settle();
    expect(world.sent).toEqual([]);
    expect(world.dialogs[0].body[0].runs[0].text).toBe(say(words));
    world.dialogs[0].actions[0].run!();
    await settle();
    expect(world.sent).toEqual([{ call: "PUT /api/v1/config/files/watch_seed", body: { edits: { "rwk.mode": mode }, digest: "d1" } }]);
    await answer({ restartRequired: false, conflict: false });
    expect(world.said.at(-1)).toBe(say(`modeDone.${mode}`));
  });

  it("switches off at once, says it at the tap, and never twice", async () => {
    world.mode = "on";
    tap("rwk-mode", "off");
    tap("rwk-mode", "off");
    await settle();
    expect(world.dialogs).toEqual([]);
    expect(world.sent).toHaveLength(1);
    expect(world.said[0]).toBe(say("modeGoing"));
    await answer({ restartRequired: false, conflict: false });
  });

  it("does nothing on the mode already in force", async () => {
    tap("rwk-mode", "off");
    await settle();
    expect([world.sent, world.dialogs]).toEqual([[], []]);
  });

  it("says a conflict and never that it is done", async () => {
    world.mode = "on";
    tap("rwk-mode", "off");
    await settle();
    await answer({ restartRequired: false, conflict: true });
    expect(world.said.at(-1)).toBe(say("savedConflict"));
  });

  it("says a restart is owed", async () => {
    world.mode = "on";
    tap("rwk-mode", "off");
    await settle();
    await answer({ restartRequired: true, conflict: false });
    expect(world.said.at(-1)).toBe(say("savedRestart"));
  });
});

describe("a tracker's switch", () => {
  it("writes the other value, once", async () => {
    tap("rwk-tracker", "c411");
    tap("rwk-tracker", "c411");
    await settle();
    expect(world.sent).toEqual([{ call: "PUT /api/v1/config/files/watch_seed",
      body: { edits: { "rwk.trackers.c411.enabled": true }, digest: "d1" } }]);
    await answer({ restartRequired: false, conflict: false });
    expect(world.said.at(-1)).toBe(say("trackerOnDone", { tracker: trackerName("c411") }));
  });
});

describe("« Chercher maintenant »", () => {
  it("asks once, said at the tap and then as queued", async () => {
    tap("rwk-search");
    tap("rwk-search");
    await settle();
    expect(world.sent.map((one) => one.call)).toEqual(["POST /api/v1/trackers/ratio-keeper/pass"]);
    expect(world.said[0]).toBe(say("searchGoing"));
    await answer({ runUid: "r" });
    expect(world.said.at(-1)).toBe(say("searchQueued"));
  });

  it("says a refusal in its code's words", async () => {
    tap("rwk-search");
    await settle();
    world.failures.splice(0).forEach((reject) => reject({ status: 409, code: "ratio.off" }));
    await settle();
    expect(world.said.at(-1)).toBe(i18next.t("refusals.ratio.off"));
  });
});

describe("« Prendre »", () => {
  it("asks first, naming the size and the seeding owed, and sends once", async () => {
    tap("rwk-take", "c411-amber-lantern");
    await settle();
    expect(world.sent).toEqual([]);
    const text = world.dialogs[0].body[0].runs[0].text;
    expect(text).toContain("The.Amber.Lantern");
    expect(text).toContain(trackerName("c411"));
    expect(text).toContain("1,1");
    expect(text).toContain(sizeOf(4 * 1024 ** 3));
    expect(text).toMatch(/3\D?jours|72/);
    world.dialogs[0].actions[0].run!();
    world.dialogs[0].actions[0].run!();
    await settle();
    expect(world.sent.map((one) => one.call))
      .toEqual(["POST /api/v1/trackers/ratio-keeper/candidates/c411-amber-lantern/take"]);
    await answer({ runUid: "r" });
  });

  const outcome = (over: Partial<Schemas["RwkCandidate"]>, pending: string | null = null): Schemas["RatioPassState"] => {
    const last = structuredClone(PASS) as Schemas["RatioPass"];
    Object.assign(last.candidates[0], over);
    return { pendingRunUid: pending, pendingCandidateId: null, last };
  };

  it("says what the server did with it, once it has", async () => {
    tap("rwk-take", "c411-amber-lantern");
    await settle();
    world.dialogs[0].actions[0].run!();
    await settle();
    world.pass = outcome({ notTaken: "trial" }, "run-9");
    await answer({ runUid: "run-9" });
    expect(world.said.at(-1)).toBe(say("takeQueued"));
    expect(settledTake(outcome({}, "run-9"))).toBeNull();
    expect(settledTake(outcome({ taken: false, notTaken: "ceiling_reached" })))
      .toBe(say("takeRefused", { why: say("reason.ceiling_reached") }));
    expect(settledTake(outcome({ taken: true, notTaken: null }))).toBeNull();
  });

  // PLAYED ON THE BUILT APP: the tab, re-read first, said « Pris » and the act then said « En file » over it.
  it("never says queued over an outcome the tab has already said", async () => {
    tap("rwk-take", "c411-amber-lantern");
    await settle();
    world.dialogs[0].actions[0].run!();
    await settle();
    world.pass = outcome({ taken: true, notTaken: null });
    world.onRefresh = () => {
      const said = settledTake(world.pass as Schemas["RatioPassState"]);
      if (said !== null) world.said.push(said);
    };
    await answer({ runUid: "run-9" });
    expect(world.said.at(-1)).toBe(say("takeDone", { title: PASS.candidates[0].title }));
  });

  it("says taken at once when the server already has", async () => {
    tap("rwk-take", "c411-amber-lantern");
    await settle();
    world.dialogs[0].actions[0].run!();
    await settle();
    world.pass = outcome({ taken: true, notTaken: null });
    await answer({ runUid: "run-9" });
    expect(world.said.at(-1)).toBe(say("takeDone", { title: PASS.candidates[0].title }));
  });
});
