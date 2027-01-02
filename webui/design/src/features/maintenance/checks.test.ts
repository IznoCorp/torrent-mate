// What a check's last run is said to have come to, and what a server event refreshes of the checks.
import i18next from "i18next";
import { describe, expect, it } from "vitest";
import "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { CHECKS_KEY } from "./checks-queries";
import { checkWords, findingKeys, resultWords } from "./checks-words";
import { maintenanceLiveRules } from "./live";

const state = (facts: Partial<Schemas["MaintenanceCheck"]>): Schemas["MaintenanceCheck"] => ({
  check: "poster_present", checkedAt: 1_780_000_000, findings: 0, unread: 0, running: false, ...facts,
});

const said = (key: string, facts?: Record<string, number>) => i18next.t(`screens.maintenance.checks.${key}`, facts);

describe("what a check's last run came to", () => {
  it("never says « nothing found » of a run that could not read everything", () => {
    expect(resultWords(state({ unread: 1 }))).toBe(said("incomplete"));
    expect(resultWords(state({}))).toBe(said("clean"));
  });

  it("says a check never run, one running, and how many media it found fault with", () => {
    expect(resultWords(state({ checkedAt: null }))).toBe(said("never"));
    expect(resultWords(state({ findings: 2, running: true }))).toBe(said("running"));
    expect(resultWords(state({ findings: 2 }))).toBe(said("found", { count: 2 }));
  });

  it("names a check in plain words, and one it has no word for by its id", () => {
    expect(checkWords("poster_present").title).not.toBe("poster_present");
    expect(checkWords("a_check_to_come").title).toBe("a_check_to_come");
  });

  it("is read again when a run waits, starts or ends", () => {
    const types = maintenanceLiveRules.filter((rule) => rule.keys.some((key) => key[0] === CHECKS_KEY[0])).flatMap((rule) => rule.types);
    expect(types).toEqual(["RunQueued", "RunAdmitted", "RunSettled"]);
  });
});

describe("the rows of a check's findings", () => {
  it("keys two folders of one medium apart, and two unidentified ones of one title and year", () => {
    const held = { title: "The Amber Tide", year: 2019, kind: "movie" as const, ref: { provider: "tmdb", providerId: "7700001" } };
    const loose = { title: "Paper Lighthouse", year: 2021, kind: "movie" as const, ref: null };
    const keys = findingKeys([held, held, loose, loose]);
    expect(new Set(keys).size).toBe(4);
    expect(findingKeys([loose, held]).at(1)).toBe(keys[0]);
  });
});
