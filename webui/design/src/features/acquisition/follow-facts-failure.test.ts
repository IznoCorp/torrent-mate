// A folder panel's facts carry the whole sentence of the failed step its card stopped on (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. `followFacts` is read over a queue held in the cache. Mutants and the case that falls:
//   M1 `failure` is never derived (always null)               → « carries the whole sentence of the reason ».
//   M2 `failure` ignores the reason and says the step alone   → « carries the whole sentence of the reason ».
//   M3 a card with no failed step gets a sentence              → « names no failure for a card that stopped on no step ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { followFacts, type FollowFacts } from "./follow-facts";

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

const TITLE = "An Invented Film";

/** A card of the title, stopped on a dispatch that said why, or on no step at all. */
function card(stop: { failedStep?: string; failedReason?: { code: string; params: Record<string, string> } }): QueueCard {
  return {
    title: TITLE, kind: "movie", ids: null, poster: null, journeyId: "tunnel-9", acquisitionId: null, mediaId: "media-9",
    ladder: [{ rung: "filed", state: "blocked", reason: "step_error", at: null }], ...stop,
  } as unknown as QueueCard;
}

/** The facts a panel reads over the queue holding these cards. */
function factsOf(blocked: QueueCard[]): FollowFacts {
  const queue = { takeable: [], inFlight: [], blocked, arrivals: [] };
  const facts = followFacts(TITLE, {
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

describe("the facts of a folder panel over a card stopped on a failed step", () => {
  it("carries the whole sentence of the reason", () => {
    const reason = { code: "step.dispatch.identity_unverified", params: { name: TITLE, cause: "staged_no_id" } };
    const facts = factsOf([card({ failedStep: "dispatch", failedReason: reason })]);
    expect(facts.failure).toBe(i18next.t("reasons.step.dispatch.identity_unverified", {
      name: TITLE, causeSaid: i18next.t("reasons.identityCause.staged_no_id"),
    }));
  });

  it("says the step alone for a card whose reason has no words", () => {
    const facts = factsOf([card({ failedStep: "dispatch" })]);
    expect(facts.failure).toBe(i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") }));
  });

  it("names no failure for a card that stopped on no step", () => {
    expect(factsOf([card({})]).failure).toBeNull();
  });
});
