// The four lines under « rangé dans la médiathèque » (operator, 2026-12-23, answer A of row 867), and the
// auditor's safeguard on the metadata line: done only when the metadata AND the posters are done, in error
// while either failed — naming the one that failed — and in progress while either runs.
//
// WHAT MAKES THIS NON-VACUOUS. Before the change the sheet drew « · trié », « · enrichi » and its three parts
// « · · métadonnées », « · · posters récupérés », « · · bande-annonce », then « · rangé »: the sheet test
// below reads six step lines and none of the operator's words. The merge cases fail on any line that says
// the metadata alone, ignoring the posters.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { shelvedSteps } from "./shelved-steps";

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

type State = "done" | "now" | "blocked" | "pending";

const ID = "acquisition-77";
const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
// Epoch seconds of two invented moments, the posters' the later.
const METADATA_AT = 1_800_000_000;
const POSTERS_AT = 1_800_000_600;

/**
 * The steps of « rangé » with the metadata and the posters in the given states.
 *
 * @param metadata The metadata's state.
 * @param posters The posters' state.
 * @returns The steps, as the journey read serves them.
 */
function stepsWith(metadata: State, posters: State) {
  const part = (rung: "metadata" | "posters", state: State, at: number) => ({
    rung, state, at: state === "pending" ? null : at, ...(state === "blocked" ? { reason: "provider_unreachable" as const } : {}),
  });
  return [
    { rung: "sorted" as const, state: "done" as const, at: METADATA_AT },
    { rung: "enriched" as const, state: "now" as const, at: METADATA_AT, steps: [
      part("metadata", metadata, METADATA_AT),
      part("posters", posters, POSTERS_AT),
      { rung: "trailer" as const, state: "pending" as const, at: null },
    ] },
    { rung: "shelved" as const, state: "pending" as const, at: null },
  ];
}

// Every combination of the two parts' states, and what the merged line says: its state, the parts named failed.
const COMBINATIONS: [State, State, string, string[]][] = [
  ["done", "done", "done", []],
  ["done", "now", "now", []],
  ["done", "blocked", "blocked", ["posters"]],
  ["done", "pending", "pending", []],
  ["now", "done", "now", []],
  ["now", "now", "now", []],
  ["now", "blocked", "blocked", ["posters"]],
  ["now", "pending", "now", []],
  ["blocked", "done", "blocked", ["metadata"]],
  ["blocked", "now", "blocked", ["metadata"]],
  ["blocked", "blocked", "blocked", ["metadata", "posters"]],
  ["blocked", "pending", "blocked", ["metadata"]],
  ["pending", "done", "pending", []],
  ["pending", "now", "now", []],
  ["pending", "blocked", "blocked", ["posters"]],
  ["pending", "pending", "pending", []],
];

describe("the metadata line merges the metadata and the posters", () => {
  it.each(COMBINATIONS)("metadata %s, posters %s: the line reads %s, failed %j", (metadata, posters, state, failed) => {
    const lines = shelvedSteps(stepsWith(metadata, posters));
    const line = lines.find((candidate) => candidate.stage.rung === "metadata");
    expect(line?.stage.state).toBe(state);
    expect(line?.failed).toEqual(failed);
  });

  it("is passed when the later of the two was, and untimed if either carries no time", () => {
    expect(shelvedSteps(stepsWith("done", "done"))[1].stage.at).toBe(POSTERS_AT);
    const untimed = stepsWith("done", "done");
    untimed[1].steps![1].at = null;
    expect(shelvedSteps(untimed)[1].stage.at).toBeNull();
  });

  it("runs since the earlier of the two running", () => {
    expect(shelvedSteps(stepsWith("now", "now"))[1].stage.at).toBe(METADATA_AT);
  });

  it("draws the four lines in the operator's order, and only those served", () => {
    expect(shelvedSteps(stepsWith("done", "done")).map((line) => line.stage.rung))
      .toEqual(["sorted", "metadata", "trailer", "shelved"]);
    // AN ENRICHMENT SERVED WITHOUT ITS PARTS says the metadata line under its own state, and no trailer line.
    expect(shelvedSteps([{ rung: "enriched", state: "now", at: METADATA_AT }]))
      .toEqual([{ stage: { rung: "metadata", state: "now", at: METADATA_AT }, failed: [] }]);
    expect(shelvedSteps([])).toEqual([]);
  });
});

/** A cache holding one card of the queue under the sheet's id, and the stages its journey answers. */
function cacheWith(stages: unknown[]): PanelCache {
  const card = { title: "An Invented Title", acquisitionId: ID, journeyId: null, ids: { tmdb: 77 }, kind: "movie" };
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

/**
 * The lines of the journey sheet whose ladder stands on « rangé » with the given parts.
 *
 * @param metadata The metadata's state.
 * @param posters The posters' state.
 * @returns Each line's name and its words.
 */
function sheetLines(metadata: State, posters: State): { c: string; v: string }[] {
  const stages = KEYS.map((rung, index) => ({
    rung, state: index < 6 ? "done" : index === 6 ? "now" : "pending", at: index < 7 ? METADATA_AT : null,
    ...(rung === "shelved" ? { steps: stepsWith(metadata, posters) } : {}),
  }));
  const descriptor = producerFor("ladder")!("" + ID, cacheWith(stages));
  const facts = (descriptor?.blocs ?? []).find((block) => block != null && block.type === "faits") as
    { lignes: { c: string; v: string }[] } | undefined;
  return facts?.lignes ?? [];
}

describe("the journey sheet under « rangé dans la médiathèque »", () => {
  it("draws the operator's four lines right under it, in his words", async () => {
    await i18next.changeLanguage("fr");
    const names = sheetLines("done", "done").map((line) => line.c);
    const under = names.indexOf(i18next.t("surfaces.ladder.rungs.shelved"));
    expect(names.slice(under, under + 5)).toEqual([
      "rangé dans la médiathèque", // french-ok: the rendered words
      "· trié par catégorie", // french-ok: the rendered words
      "· métadonnées écrites", // french-ok: the rendered words
      "· bande-annonce récupérée", // french-ok: the rendered words
      "· déplacé sur un disque", // french-ok: the rendered words
    ]);
  });

  it("names a failed poster fetch, with its cause", () => {
    const line = sheetLines("done", "blocked").find((candidate) => candidate.c === "· métadonnées écrites"); // french-ok: the rendered words
    expect(line?.v).toBe("en échec — affiches : fournisseur injoignable"); // french-ok: the rendered words
  });

  it("names both parts when both failed", () => {
    const line = sheetLines("blocked", "blocked").find((candidate) => candidate.c === "· métadonnées écrites"); // french-ok: the rendered words
    expect(line?.v).toBe("en échec — métadonnées et affiches : fournisseur injoignable"); // french-ok: the rendered words
  });
});
