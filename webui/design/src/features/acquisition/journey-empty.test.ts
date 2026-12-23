// A journey no stage is recorded for says so, in place of an empty list.
//
// The rehearsal's screen reading (finding 7): a card's « Parcours de l'acquisition » opened on an empty bar — the
// facts block with no line — above « Une étape non encore atteinte affiche « à venir » », which no line showed.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";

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

const ID = "acquisition-41";
const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** A cache holding one card of the queue under the sheet's id, and the stages its journey answers. */
function cacheWith(stages: unknown[]): PanelCache {
  const card = { title: "An Invented Title", acquisitionId: ID, journeyId: null, ids: { tmdb: 41 }, kind: "movie" };
  return {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return stages as Result;
      if (address === "/api/v1/acquisition/to-handle") {
        return { arrivals: [], inFlight: [card], blocked: [], takeable: [] } as Result;
      }
      return undefined;
    },
  };
}

/** The blocks of the journey sheet over the given stages. */
function blocksOver(stages: unknown[]): { type: string; text?: string; lignes?: unknown[] }[] {
  const descriptor = producerFor("ladder")!("" + ID, cacheWith(stages));
  if (descriptor === null) throw new Error("the journey sheet did not open");
  return (descriptor.blocs ?? []).filter((block) => block !== null) as { type: string; text?: string; lignes?: unknown[] }[];
}

describe("the journey sheet, by the stages its journey answers", () => {
  it("says no stage is recorded, and draws neither an empty list nor the note on stages to come", async () => {
    await i18next.changeLanguage("fr");
    const blocks = blocksOver([]);
    expect(blocks.map((block) => block.text)).toContain(i18next.t("panels.journey.noStage"));
    expect(blocks.some((block) => block.type === "faits")).toBe(false);
    expect(blocks.map((block) => block.text)).not.toContain(i18next.t("panels.journey.provenanceNote"));
  });

  it("draws the ladder and its note as before when stages are recorded", () => {
    const stages = KEYS.map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending", at: null }));
    const blocks = blocksOver(stages);
    expect(blocks.find((block) => block.type === "faits")?.lignes?.length).toBeGreaterThanOrEqual(KEYS.length);
    expect(blocks.map((block) => block.text)).toContain(i18next.t("panels.journey.provenanceNote"));
    expect(blocks.map((block) => block.text)).not.toContain(i18next.t("panels.journey.noStage"));
  });
});
