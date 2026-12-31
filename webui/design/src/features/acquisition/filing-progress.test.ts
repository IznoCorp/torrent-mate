// A medium being copied onto its disk says so on its card and on its journey sheet, under « rangé » alone.
//
// WHAT MAKES THIS NON-VACUOUS. Each case is read over the SAME ladder with and without the copy.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { filingCardLine, filingLine } from "../../lib/filing-progress";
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
const FILING: Schemas["FilingProgress"] = {
  item: "An Invented Title (2024)", disk: "Disk1", folder: "movies/An Invented Title (2024)", state: "copying",
  since: 1790000000, bytesDone: 5, bytesTotal: 10, etaSeconds: 480, position: null, queueLength: null,
};
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

const STEPS = [{ rung: "sorted", state: "done", at: 1790000000 }, { rung: "shelved", state: "now", at: 1790000001 }];

/** A ladder standing on its running « rangé », the copy carried there when given. */
function ladder(filing: Schemas["FilingProgress"] | null) {
  return RUNGS.map((rung, index) => ({
    rung, state: index < 6 ? "done" : index === 6 ? "now" : "pending", at: index < 7 ? 1790000000 + index : null,
    ...(rung === "shelved" ? { steps: STEPS, ...(filing === null ? {} : { filing }) } : {}),
  }));
}

/** The lines of the journey sheet over a ladder, each with its value, then its note. */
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
  const facts = blocks.find((block) => block?.type === "faits") as { lignes: { c: string; v: string }[] } | undefined;
  const note = blocks.find((block) => block?.type === "note") as { text: string } | undefined;
  return [...(facts?.lignes ?? []).map((line) => `${line.c} ${line.v}`), note?.text ?? ""];
}

const card = (filing: Schemas["FilingProgress"] | null) => mediumCardMarkup({
  title: "An Invented Title", ladder: ladder(filing) as unknown as MediumCard["ladder"],
});

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the journey sheet over a medium being copied", () => {
  it("says the copy in places already there: its disk beside the move, its figures in the note, no line added", () => {
    const lines = linesOver(ladder(FILING));
    const move = i18next.t("surfaces.ladder.step", { name: i18next.t("surfaces.ladder.steps.shelved") });
    const toward = `${move} ${i18next.t("surfaces.filing.toward", { disk: FILING.disk })}`;
    const without = linesOver(ladder(null));
    expect(without.at(-1)).toBe(i18next.t("panels.journey.provenanceNote"));
    expect(lines).toEqual([...without.slice(0, -1).map((line) => (line.startsWith(move) ? toward : line)), filingCardLine(FILING)]);
  });
});

describe("the card over a medium being copied", () => {
  it("says the copy as its reason line, with its bar", () => {
    expect(card(FILING)).toContain(filingLine(FILING));
    expect(card(FILING)).toMatch(/<progress[^>]*data-part="card\/progress"[^>]*value="0.5"/);
  });

  it("draws neither without a copy, and no bar while it waits its turn", () => {
    expect(card(null)).not.toMatch(/card\/reason|card\/progress/);
    const waiting = card({ ...FILING, state: "waiting", bytesDone: 0 });
    expect(waiting).toContain("card/reason");
    expect(waiting).not.toContain("card/progress");
  });
});
