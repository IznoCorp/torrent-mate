// The « ⋮ » sheet's explanation follows the scheduler's read, and the sheet asks for that read.
//
// ITS FACTS ARE A LIVE BLOCK, held by `app/check-sheet.test.tsx`: the last pass, the next one, the button.
import { describe, expect, it } from "vitest";
import "../../lib/unit-words";
import { needsFor, producerFor, type PanelCache } from "../../ui/panel/contract";
import "./panel-more";

/** The scheduler read's address, as Système asks it. */
const SCHEDULERS_KEY = ["/api/v1/maintenance/schedulers"];

/** A `follow-detect` fact, in the contract's names. */
const detection = (lastAt: number | null, nextAt: number | null, enabled = true) => ({
  id: "follow-detect", enabled, cron: "30 3 * * *", lastAt, lastOutcome: lastAt === null ? null : "success",
  lastRunUid: null, nextAt, state: "on_time",
});

/** A cache holding the scheduler read, the way the query cache answers it. */
const holding = (facts: object[] | undefined): PanelCache => ({
  held: <Result>(key: readonly unknown[]) =>
    (JSON.stringify(key) === JSON.stringify(SCHEDULERS_KEY) ? facts : undefined) as Result | undefined,
});

describe("the « ⋮ » sheet's read", () => {
  it("is asked for before the sheet opens", () => {
    expect(needsFor("more", "").map((need) => need.queryKey)).toContainEqual(SCHEDULERS_KEY);
  });
});

// The sheet's explanation follows the same read (row 786, item j).
//
// WHAT MAKES THIS NON-VACUOUS. With the detection off the sheet said « Se fait automatiquement à intervalles
// réguliers. » right above « Aucune : la détection est désactivée »: one sheet, two answers to one question.
describe("the « ⋮ » sheet's explanation", () => {
  const AUTOMATIC = "Se fait automatiquement"; // french-ok: the promise an off detection must not make
  const OFF = "La détection automatique est désactivée"; // french-ok: what an off detection says instead

  /** The explanation the sheet prints over one cache. */
  const explained = (cache: PanelCache): string => String(producerFor("more")?.("", cache)?.meta ?? "");

  it("promises no automatic pass when the read says the detection is off", () => {
    const said = explained(holding([detection(null, null, false)]));
    expect(said).toContain(OFF);
    expect(said).not.toContain(AUTOMATIC);
  });

  it("keeps its promise when the detection is on, and while the read is out", () => {
    for (const cache of [holding([detection(1_786_323_600, 1_786_410_000)]), holding(undefined)]) {
      expect(explained(cache)).toContain(AUTOMATIC);
      expect(explained(cache)).not.toContain(OFF);
    }
  });
});
