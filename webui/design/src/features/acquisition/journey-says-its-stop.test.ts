// The journey sheet of a stopped medium says what stops it, as its card does (lot DD, every state read).
//
// WHAT MAKES THIS NON-VACUOUS. Opened by « Voir le parcours » from a card that said « TMDB ne répond pas », the sheet
// drew « — » beside the stopped stage and no cause at all. Mutants: the cause is not noted; the stage keeps the mark of
// no time; a failed step says its cause twice; a closed journey says it waits for the automatic handling.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { splitOnTrigger } from "./trigger-wait";
import type { QueueCard } from "../../lib/engine-queue";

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

const ID = "acquisition-91";
type Rung = { rung: string; state: string; reason?: string; resumes?: string; provider?: string; at: number | null };

/**
 * The sheet of a card stopped on one rung.
 *
 * @param stopped The rung.
 * @param more What the card says beside.
 * @returns The sheet's blocks.
 */
function sheetOf(stopped: Rung, more: object = {}) {
  const ladder = [{ rung: "arrived", state: "done", at: 1_790_000_000 }, stopped];
  const card = {
    title: "An Invented Film", acquisitionId: ID, journeyId: "tunnel-91", ids: { tmdb: 91 }, kind: "movie", ladder, ...more,
  };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return ladder as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (address === "/api/v1/acquisition/to-handle")
        return { arrivals: [], inFlight: [], blocked: [card], takeable: [] } as Result;
      return undefined;
    },
  };
  return (producerFor("ladder")!(ID, cache)?.blocs ?? []).filter((block) => block != null);
}

/** The notes of a sheet. */
const notes = (blocks: ReturnType<typeof sheetOf>) =>
  blocks.flatMap((block) => (block.type === "note" ? [(block as { text: string }).text] : []));

/** What a sheet says beside its second stage. */
const beside = (blocks: ReturnType<typeof sheetOf>) =>
  blocks.flatMap((block) => (block.type === "faits" ? (block as unknown as { lignes: { v: string }[] }).lignes : []))[1]?.v;

const SILENT: Rung = { rung: "scraped", state: "blocked", reason: "provider_unreachable", resumes: "auto", provider: "tmdb", at: null };
const TO_CHOOSE: Rung = { rung: "scraped", state: "blocked", reason: "identity_pending", resumes: "hand", at: null };
const FAILED: Rung = { rung: "scraped", state: "blocked", reason: "step_error", resumes: "hand", at: null };

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the journey sheet of a stopped medium", () => {
  it("says what it waits for, and that it goes on alone", () => {
    const sheet = sheetOf(SILENT);
    expect(notes(sheet).filter((text) => text.startsWith("TMDB ne répond pas"))).toHaveLength(1); // french-ok: rendered text
    expect(beside(sheet)).toBe(i18next.t("surfaces.ladder.waitingUntimed"));
  });

  it("says a choice of identity is awaited", () => {
    const sheet = sheetOf(TO_CHOOSE);
    expect(notes(sheet)).toContain(i18next.t("surfaces.ladder.reasons.identity_pending"));
    expect(beside(sheet)).toBe(i18next.t("surfaces.ladder.waitingUntimed"));
  });

  it("says what Plex recognised instead", () => {
    const sheet = sheetOf({ rung: "verified", state: "blocked", reason: "plex_match", resumes: "hand", at: null },
      { plexMatch: { found: true, title: "Another Film", ids: { tmdb: 92 } } });
    expect(notes(sheet)).toContain(i18next.t("surfaces.card.plexMatch", { title: "Another Film" }));
  });

  it("says a failed step once, its stage stopped and never « — »", () => {
    const sheet = sheetOf(FAILED, { failedStep: "scrape" });
    expect(notes(sheet).filter((text) => text.includes(i18next.t("screens.run.step.scrape")))).toHaveLength(1);
    expect(beside(sheet)).toBe(i18next.t("surfaces.ladder.stoppedUntimed"));
  });
});

describe("a closed journey beside a trigger that is off", () => {
  it("does not wait for it: nothing of it will be filed", () => {
    const ladder = [{ rung: "downloading", state: "done" }, { rung: "arrived", state: "pending" }];
    const closed = { title: "An Invented Film", ladder, closure: { reason: "torrent_removed", at: 1 } } as unknown as QueueCard;
    const open = { title: "Another", ladder } as unknown as QueueCard;
    expect(splitOnTrigger([closed, open], "configuration")).toEqual({ flying: [closed], waiting: [open] });
  });
});
