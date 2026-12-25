// The journey panel says a failed step's whole sentence, once, above the acts that answer it (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The card says the step and a short cause; the whole sentence with its way out is the
// panel's, and the run page's. Mutants and the case that falls on each:
//   M1 the panel draws no line                                  → « says the whole sentence … above the acts ».
//   M2 the panel's words differ from the run page's             → « is the sentence the run page says … ».
//   M3 a reason with no words draws an empty line, not the step → « says the step alone … never an empty line ».
//   M4 a card with no failed step gets the line too             → « leaves the panel of a card with no failed step as it was ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { runErrorInWords } from "../../lib/reasons";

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

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

const ID = "acquisition-88";
const JOURNEY = "tunnel-88";
const UNVERIFIED = "step.dispatch.identity_unverified";
const NAME = "An Invented Film (2020)";

type Reason = { code: string; params: Record<string, string> };

/**
 * A cache holding one card stopped on a dispatch, with its journey's stages.
 *
 * @param stopped What the card serves of its failure: the step and the reason, either of which may be absent.
 * @returns The cache.
 */
function cacheWith(stopped: { failedStep?: string; failedReason?: Reason }): PanelCache {
  const card = { title: "An Invented Film", acquisitionId: ID, journeyId: JOURNEY, ids: { tmdb: 88 }, kind: "movie", ...stopped };
  return {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return [{ rung: "filed", state: "blocked", at: 1_790_000_000 }] as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (address === "/api/v1/acquisition/to-handle")
        return { arrivals: [], inFlight: [], blocked: [card], takeable: [] } as Result;
      return undefined;
    },
  };
}

/** The blocks of the sheet produced over the cache. */
function sheetBlocks(cache: PanelCache) {
  const descriptor = producerFor("ladder")!(ID, cache);
  if (descriptor === null) throw new Error("the journey sheet did not open");
  return (descriptor.blocs ?? []).filter(
    (block): block is NonNullable<typeof block> => block !== null && block !== undefined,
  );
}

/** The text of every note of a sheet. */
const notes = (cache: PanelCache): string[] =>
  sheetBlocks(cache).flatMap((block) => (block.type === "note" ? [(block as { text: string }).text] : []));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the journey panel of a card stopped on a dispatch", () => {
  it.each(["old_style_nfo", "no_id", "unreadable", "staged_no_id", "no_common_provider"])(
    "says the whole sentence of the cause %s, directly above the acts", (cause) => {
      const reason = { code: UNVERIFIED, params: { name: NAME, cause } };
      const sheet = sheetBlocks(cacheWith({ failedStep: "dispatch", failedReason: reason }));
      const said = i18next.t("reasons.step.dispatch.identity_unverified", {
        name: NAME, causeSaid: i18next.t(`reasons.identityCause.${cause}`),
      });
      const at = sheet.findIndex((block) => block.type === "note" && (block as { text: string }).text === said);
      expect(at, "the whole sentence is a note of the panel").toBeGreaterThan(-1);
      expect(sheet[at + 1]?.type, "and the acts stand right under it").toBe("actions");
    });

  it("is the sentence the run page says for the same reason", () => {
    for (const cause of ["old_style_nfo", "staged_no_id", "no_common_provider"]) {
      const reason = { code: UNVERIFIED, params: { name: NAME, cause } };
      const run = runErrorInWords({ error: null, errorCode: null, errorParams: null, failedReason: reason } as never);
      expect(notes(cacheWith({ failedStep: "dispatch", failedReason: reason }))).toContain(run);
    }
  });

  it("says the step alone for a reason this build has no words for, never an empty line", () => {
    const step = i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") });
    const reason = { code: "step.dispatch.no_such_code", params: { name: NAME } };
    expect(notes(cacheWith({ failedStep: "dispatch", failedReason: reason }))).toContain(step);
    expect(notes(cacheWith({ failedStep: "dispatch" }))).toContain(step);
    expect(notes(cacheWith({ failedStep: "dispatch", failedReason: reason })).every((text) => text.trim() !== "")).toBe(true);
  });

  it("leaves the panel of a card with no failed step as it was", () => {
    const plain = sheetBlocks(cacheWith({}));
    const failed = sheetBlocks(cacheWith({ failedStep: "dispatch", failedReason: { code: UNVERIFIED, params: { name: NAME } } }));
    expect(failed).toHaveLength(plain.length + 1);
    const step = i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") });
    expect(notes(cacheWith({}))).not.toContain(step);
  });
});
