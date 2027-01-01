// The panel of a download complete the triage keeps (seeding only, or not this instance's) says what its card says and
// offers no identification (preprod reading of 2026-12-26, the film « Avatar 5 »).
//
// WHAT MAKES THIS NON-VACUOUS. `followFacts` is read over a queue holding the card, and `primaryAction` over those
// facts. Mutants and the case that falls:
//   M1 the triage-left card counts as to resolve          → « is not to resolve, and its first act opens no identification ».
//   M2 the facts carry no triage wait                      → « carry the triage's reason ».
//   M3 the chip words the rung as one under way            → « stand on the reason's short words, never on a rung under way ».
//   M4 a card blocked for an identity loses « Résoudre »   → « a card blocked on its identity is still to resolve ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { followFacts, type FollowFacts } from "./follow-facts";
import { primaryAction } from "./follow-actions";

const held = vi.hoisted(() => ({ blocked: [] as unknown[] }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: held.blocked, stuck: [], moving: [], settled: [], inFlight: [] }),
}));

const TITLE = "Glass Harbour";
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** The card of a film downloaded and left by the triage, or blocked on its identity. */
function card(arrived: Record<string, unknown>): QueueCard {
  return {
    title: TITLE, kind: "movie", ids: { tmdb: 9001 }, poster: null, journeyId: null, acquisitionId: 7,
    ladder: RUNGS.map((rung, index) => index < 4 ? { rung, state: "done", at: 10 }
      : index === 4 ? { rung, at: null, ...arrived } : { rung, state: "pending", at: null }),
  } as unknown as QueueCard;
}

/** The facts a panel reads over the queue holding these cards. */
function factsOf(blocked: QueueCard[]): FollowFacts {
  held.blocked = blocked;
  const queue = { takeable: [], inFlight: [], blocked, arrivals: [] };
  const facts = followFacts({ title: TITLE, own: () => true }, {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  });
  if (facts === null) throw new Error("the panel has no facts");
  return facts;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe.each(["kept_for_seeding", "not_own"])("the panel's facts of a download the triage leaves alone (%s)", (reason) => {
  const left = () => factsOf([card({ state: "waiting", reason, resumes: "hand", blockedSince: 900 })]);

  it("is not to resolve, and its first act opens no identification", () => {
    const facts = left();
    expect(facts.toResolve).toBe(false);
    expect(Object.keys(primaryAction(facts)?.target ?? {})).not.toContain("resolution");
  });

  it("carry the triage's reason", () => {
    expect(left().triageWait).toBe(reason);
  });

  it("stand on the reason's short words, never on a rung under way", () => {
    const facts = left();
    expect(facts.stage).toBe(i18next.t(`surfaces.ladder.causeShort.${reason}`));
    expect(facts.stage).not.toBe(i18next.t("surfaces.ladder.rungsInProgress.arrived"));
  });
});

describe("a card blocked on its identity", () => {
  it("is still to resolve", () => {
    const facts = factsOf([card({ state: "blocked", reason: "ambiguous_identity" })]);
    expect(facts.toResolve).toBe(true);
    expect(facts.triageWait).toBeNull();
    expect(Object.keys(primaryAction(facts)?.target ?? {})).toContain("resolution");
  });
});
