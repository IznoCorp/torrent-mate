// Row 954: a download the reswitch judged dead and whose replacement it holds back says so, on the acquisition card
// in « En vol » (since when) and on the journey sheet (since when, then the cause last read and when).
//
// WHAT MAKES THIS NON-VACUOUS. Each case is read over the SAME ladder with and without the record: the lines appear
// only with it, and only on the rung that runs — a ladder whose download finished says nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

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
const WITHHELD = { reason: "disk_full", since: 1790812800, readAt: 1790899200 };
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** A ladder standing on its running « téléchargement », the record carried on that rung when given. */
function ladder(withheld: typeof WITHHELD | null, state = "now") {
  return RUNGS.map((rung, index) => ({
    rung, state: index < 3 ? "done" : index === 3 ? state : "pending", at: index < 4 ? 1790000000 + index : null,
    ...(rung === "downloading" && withheld !== null ? { replacementWithheld: withheld } : {}),
  }));
}

/** The lines of the journey sheet over a ladder. */
function linesOver(stages: unknown[]): string[] {
  const card = { title: "An Invented Title", acquisitionId: ID, journeyId: null, ids: { tmdb: 41 }, kind: "movie" };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return stages as Result;
      if (address === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [card], blocked: [], takeable: [] } as Result;
      return undefined;
    },
  };
  const blocks = producerFor("ladder")!(ID, cache)?.blocs ?? [];
  const facts = blocks.find((block) => block?.type === "faits") as { lignes: { c: string }[] } | undefined;
  return (facts?.lignes ?? []).map((line) => line.c);
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the journey sheet over a download whose replacement is held back", () => {
  it("says since when, then the cause last read, right under the « téléchargement » rung", () => {
    const lines = linesOver(ladder(WITHHELD));
    const at = lines.indexOf(i18next.t("surfaces.ladder.rungs.downloading"));
    expect(lines[at + 1]).toMatch(/^Remplacement suspendu depuis le \d+(?:er)?\s\S+,\s\d{1,2}\sh\s\d{2}$/);
    expect(lines[at + 2]).toMatch(/^Cause constatée le \d+(?:er)?\s\S+,\s\d{1,2}\sh\s\d{2} : le disque de téléchargement est plein$/);
    expect(lines[at + 3]).toBe(i18next.t("surfaces.ladder.rungs.arrived"));
  });

  it("says nothing of it without the record", () => {
    expect(linesOver(ladder(null)).some((line) => line.startsWith("Remplacement suspendu"))).toBe(false);
  });
});

describe("the acquisition card in « En vol » over a download whose replacement is held back", () => {
  const card = (withheld: typeof WITHHELD | null) => mediumCardMarkup({
    title: "An Invented Title", ladder: ladder(withheld) as unknown as MediumCard["ladder"],
  });

  it("says since when, as its reason line", () => {
    expect(card(WITHHELD)).toMatch(/data-part="card\/reason"[^>]*>Remplacement suspendu depuis le \d+(?:er)?\s\S+</);
  });

  it("draws no reason line without the record", () => {
    expect(card(null)).not.toContain('data-part="card/reason"');
  });
});
