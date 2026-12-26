// The « ⋮ » sheet's two facts are READ, not declared (preprod D-01, product-intent § 13).
//
// THE SHEET SAID « il y a 22 min » AND « dans 38 min » FOREVER: two strings in the source,
// whatever the detection had actually done. Each case below hands the producer the scheduler
// read Système draws (`GET /maintenance/schedulers`, the `follow-detect` job) and asks the sheet
// what it says; the values must follow the read, and the sheet must ask for that read to land.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { momentOf } from "../../lib/clock";
import { needsFor, producerFor, type FactLine, type PanelCache } from "../../ui/panel/contract";
import "./panel-more";

/** The scheduler read's address, as Système asks it. */
const SCHEDULERS_KEY = ["/api/v1/maintenance/schedulers"];

/** The constants the sheet used to print whatever the detection did. */
const OLD_CONSTANTS = ["il y a 22 min", "dans 38 min"]; // french-ok: the retired constants, asserted absent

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

/** The sheet's two fact lines, caption to value. */
function facts(cache: PanelCache): Record<string, string> {
  const descriptor = producerFor("more")?.("", cache);
  if (!descriptor) throw new Error("the « more » sheet has no descriptor");
  const block = (descriptor.blocs ?? []).find((one) => one?.type === "faits") as { lignes: FactLine[] } | undefined;
  return Object.fromEntries((block?.lignes ?? []).map((line) => [line.c, line.v]));
}

const LAST = i18next.t("panels.standby.lastPass");
const NEXT = i18next.t("panels.standby.nextPass");

describe("the « ⋮ » sheet's two facts", () => {
  it("say the detection's last and next pass, read from the scheduler", () => {
    const last = 1_786_323_600;
    const next = 1_786_410_000;
    const said = facts(holding([detection(last, next)]));
    expect(said[LAST]).toBe(momentOf(last));
    expect(said[NEXT]).toBe(momentOf(next));
  });

  it("move with the read: another pass, another sheet", () => {
    const first = facts(holding([detection(1_786_323_600, 1_786_410_000)]));
    const later = facts(holding([detection(1_786_410_000, 1_786_496_400)]));
    expect(later[LAST]).not.toBe(first[LAST]);
    expect(later[NEXT]).not.toBe(first[NEXT]);
  });

  it("print neither retired constant", () => {
    for (const said of [holding([detection(1_786_323_600, 1_786_410_000)]), holding(undefined)].map(facts)) {
      expect(Object.values(said)).not.toEqual(expect.arrayContaining(OLD_CONSTANTS));
      for (const value of Object.values(said)) expect(OLD_CONSTANTS).not.toContain(value);
    }
  });

  it("claim nothing the read does not hold: no pass yet, and a detection that is off", () => {
    const said = facts(holding([detection(null, null, false)]));
    expect(said[LAST]).toBe(i18next.t("panels.standby.neverRan"));
    expect(said[NEXT]).toBe(i18next.t("panels.standby.noNext"));
  });

  it("ask for the scheduler read to have landed before the sheet opens", () => {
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

// The last pass says how it ended (preprod reading of 2026-12-26): a detection that failed read as a check that took
// place, where Système words the same fact « … — elle a échoué ».
describe("the « ⋮ » sheet's last pass says its outcome", () => {
  const last = 1_786_323_600;
  const ended = (lastOutcome: string) => facts(holding([{ ...detection(last, null), lastOutcome }]))[LAST];

  it.each([["error", "lastFailed"], ["killed", "lastKilled"], ["incomplete", "lastIncomplete"]])(
    "a pass that ended %s says so beside its time", (outcome, key) => {
      expect(ended(outcome)).toBe(i18next.t(`panels.standby.${key}`, { when: momentOf(last) }));
      expect(ended(outcome)).not.toBe(momentOf(last));
    });

  it("a pass that succeeded says its time alone", () => {
    expect(ended("success")).toBe(momentOf(last));
  });
});
