// ONE served reason is said in the SAME words by the folder panel, the journey panel and the run page (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The three places are asked the same served reason, each through its own door, and the
// three sentences must be equal and be words (never the bare code, never an empty line). Per-file tests pin each place
// to the catalogue; none held the three to each other, which is how the sandbox refusal said two sentences (the panels
// the catalogue's line, the run page its plain one) and passed every unit test. Mutants and the rows that fall:
//   M1 the folder panel words the reason by itself (`failuresOf`)  → the cause row, the scrape row, the sandbox row.
//   M2 the journey panel words the reason by itself (`panel-journey.ts`) → the same three rows.
//   M3 the run page words the reason by itself (`runErrorInWords`)  → the same three rows.
//   M4 `knownReasonInWords` words the sandbox refusal by the batch line, not the run page's plain one (the base of
//      this fix: the panels said the batch line, the run page its own) → « the same when the passage serves the marker ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import type { PanelCache } from "../../ui/panel/contract";
import { runErrorInWords } from "../../lib/reasons";
import { followFacts } from "./follow-facts";

const held = vi.hoisted(() => ({ blocked: [] as unknown[] }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: held.blocked, stuck: [], moving: [], settled: [], inFlight: [] }),
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

const TITLE = "An Invented Film";
const ID = "acquisition-77";
const JOURNEY = "tunnel-77";

type Reason = { code: string; params: Record<string, string | number | boolean> };

/** One card of the title, stopped on a dispatch that served this reason. */
function cardOf(reason: Reason): QueueCard {
  return {
    title: TITLE, kind: "movie", ids: { tmdb: 77 }, poster: null, journeyId: JOURNEY, acquisitionId: ID, mediaId: "media-77",
    ladder: [{ rung: "filed", state: "blocked", reason: "step_error", at: null }],
    failedStep: "dispatch", failedReason: reason,
  } as unknown as QueueCard;
}

/** What the folder panel says of the reason: the sentences of its facts. */
function folderPanelSays(reason: Reason): string[] {
  const queue = { takeable: [], inFlight: [], blocked: [cardOf(reason)], arrivals: [] };
  const facts = followFacts({ title: TITLE, own: () => true }, {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  });
  if (facts === null) throw new Error("the folder panel has no facts");
  return facts.failures;
}

/** What the journey panel says of the reason: the notes of its sheet. */
function journeyPanelSays(reason: Reason): string[] {
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return [{ rung: "filed", state: "blocked", at: 1_790_000_000 }] as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (address === "/api/v1/acquisition/to-handle")
        return { arrivals: [], inFlight: [], blocked: [cardOf(reason)], takeable: [] } as Result;
      return undefined;
    },
  };
  const descriptor = producerFor("ladder")!(ID, cache);
  if (descriptor === null) throw new Error("the journey sheet did not open");
  return (descriptor.blocs ?? []).flatMap((block) => (block?.type === "note" ? [(block as { text: string }).text] : []));
}

/** What the run page says of the failure of a passage that served this reason (its `failedReason`). */
function runPageSays(reason: Reason, errorParams: Record<string, string> | null = null): string | null {
  return runErrorInWords({
    error: "dispatch skipped: raw line", errorCode: errorParams === null ? null : "dispatch_refused", errorParams,
    failedReason: reason,
  } as never);
}

/** The reasons asked, each with the failure it must never say: the bare code, the guard's raw line. */
const REASONS: ReadonlyArray<readonly [string, Reason]> = [
  ...(["old_style_nfo", "no_id", "unreadable", "staged_no_id", "no_common_provider"] as const).map(
    (cause) => [`identity_unverified, cause ${cause}`,
      { code: "step.dispatch.identity_unverified", params: { name: TITLE, cause } }] as const),
  ["identity_unverified, no cause served", { code: "step.dispatch.identity_unverified", params: { name: TITLE } }],
  ["merge_landing_kept", { code: "step.dispatch.merge_landing_kept", params: { name: TITLE, path: "/disk/An Invented Film" } }],
  ["the sandbox refusal", { code: "step.dispatch.destination_refused", params: { name: TITLE } }],
  ["a scrape code", { code: "step.scrape.scraped", params: { name: TITLE, nfo: 1, artwork: 2, episodes: 0 } }],
];

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("one served reason, asked of the folder panel, the journey panel and the run page", () => {
  it.each(REASONS)("%s: the three say the same words", (_label, reason) => {
    held.blocked = [cardOf(reason)];
    const run = runPageSays(reason);
    const folder = folderPanelSays(reason);
    const journey = journeyPanelSays(reason);
    expect(run, "the run page has words for it").not.toBeNull();
    expect(folder, "the folder panel says it once").toEqual([run]);
    expect(journey, "the journey panel says it").toContain(run);
    expect(run).not.toContain(reason.code);
    expect(run).not.toContain("{{");
    expect(run).not.toContain("raw line");
  });

  it("says the sandbox refusal the same when the passage serves the guard's marker beside its reason", () => {
    const reason = { code: "step.dispatch.destination_refused", params: { name: TITLE } };
    held.blocked = [cardOf(reason)];
    const run = runPageSays(reason, { action: "error", reason: "raw line", refusal: "outside_sandbox" });
    expect(folderPanelSays(reason)).toEqual([run]);
    expect(journeyPanelSays(reason)).toContain(run);
    expect(run).toBe(i18next.t("screens.run.dispatchOutsideSandbox"));
  });
});
