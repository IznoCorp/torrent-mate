// A folder panel's facts carry the whole sentence of the failed step its card stopped on (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. `followFacts` is read over a queue held in the cache. Mutants and the case that falls:
//   M1 `failures` is never derived (always empty)             → « carries the whole sentence of the reason ».
//   M2 `failures` ignores the reason and says the step alone  → « carries the whole sentence of the reason ».
//   M3 a card with no failed step gets a sentence              → « names no failure for a card that stopped on no step ».
//   M4 `failures` reads the first stopped card only            → « says each cause of two cards, in the cards' order ».
//   M5 `failures` keeps a sentence once per card               → « says one sentence once for two cards of one cause ».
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
function factsOf(blocked: QueueCard[], arrivals: QueueCard[] = [], journeyId?: string): FollowFacts {
  const queue = { takeable: [], inFlight: [], blocked, arrivals };
  const own = (one: QueueCard) => one.journeyId === journeyId;
  const facts = followFacts({ title: TITLE, own: journeyId === undefined ? () => true : own }, {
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
    expect(facts.failures).toEqual([i18next.t("reasons.step.dispatch.identity_unverified", {
      name: TITLE, causeSaid: i18next.t("reasons.identityCause.staged_no_id"),
    })]);
  });

  it("is the journey's own, opened on one another's card stands for", () => {
    const reason = { code: "step.dispatch.identity_unverified", params: { name: TITLE, cause: "staged_no_id" } };
    const alike = ["tunnel-1", "tunnel-2"].map((journeyId) => (
      { ...card({ failedStep: "dispatch", failedReason: reason }), journeyId }) as QueueCard);
    const facts = factsOf([], alike, "tunnel-2");
    expect(facts).toMatchObject({ journeyId: "tunnel-2", errorMedium: "media-9", tunnelError: true });
    expect(facts.failures).toHaveLength(1);
    // Named by the title they share, one journey still answers for both.
    expect(factsOf([], alike).journeyId).toBe("tunnel-1");
  });

  it("says each cause of two cards, in the cards' order", () => {
    const refused = (cause: string) => ({ code: "step.dispatch.identity_unverified", params: { name: TITLE, cause } });
    const said = (cause: string) => i18next.t("reasons.step.dispatch.identity_unverified", {
      name: TITLE, causeSaid: i18next.t(`reasons.identityCause.${cause}`),
    });
    const facts = factsOf([
      card({ failedStep: "dispatch", failedReason: refused("old_style_nfo") }),
      card({ failedStep: "dispatch", failedReason: refused("staged_no_id") }),
    ]);
    expect(facts.failures).toEqual([said("old_style_nfo"), said("staged_no_id")]);
  });

  it("says the whole sentence of a known reason the card has no short form for", () => {
    const params = { name: TITLE, path: "/disk/An Invented Film" };
    const facts = factsOf([card({ failedStep: "dispatch", failedReason: { code: "step.dispatch.merge_landing_kept", params } })]);
    expect(facts.failures).toEqual([i18next.t("reasons.step.dispatch.merge_landing_kept", params)]);
  });

  it("says one sentence once for two cards of one cause", () => {
    const reason = { code: "step.dispatch.identity_unverified", params: { name: TITLE, cause: "no_id" } };
    const facts = factsOf([
      card({ failedStep: "dispatch", failedReason: reason }),
      card({ failedStep: "dispatch", failedReason: reason }),
    ]);
    expect(facts.failures).toHaveLength(1);
  });

  it("says the step alone for a card whose reason has no words", () => {
    const facts = factsOf([card({ failedStep: "dispatch" })]);
    expect(facts.failures).toEqual([i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") })]);
  });

  it("names no failure for a card that stopped on no step", () => {
    expect(factsOf([card({})]).failures).toEqual([]);
  });
});
