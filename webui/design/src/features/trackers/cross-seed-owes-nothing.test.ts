// A CROSS-SEED OWES NOTHING (ruling 2027-01-01): one chip saying where it comes from, no obligation word, no
// date, no seed time nor ratio on its panel, and « over » for the filter.
import i18next from "i18next";
import { beforeAll, describe, expect, it } from "vitest";

import fr from "../../i18n/fr.json";
import { outcomeOf } from "./obligation-outcome";
import { standsOpen, stateOf } from "./obligation-state";
import { factsOf } from "./panel-torrent";
import type { Download, Obligation } from "./queries";
import { owesNothing } from "./ratio-unfinished";
import { codesOf } from "./torrent-card";
import { torrentsInView } from "./torrents-in-view";

beforeAll(async () => {
  await i18next.init({ lng: "fr", resources: { fr: { translation: fr } } });
});

const ENTRY = {
  infoHash: "a".repeat(40), name: "Invented.Show.S02.1080p-GRP", title: "Invented Show", kind: "season", season: 2,
  episode: null, state: "seeding", progress: 1, sizeBytes: 1000, errorCode: null, ids: null, tracker: "draupnirr",
  provenance: "crossSeed", ratio: 0, deadline: null, deadlineState: "nothingOwed", rulesTracker: null,
  swarmSeeds: 3, addedAt: 1_790_000_000, downloadedBytes: 0, uploadedBytes: 0, uploadRate: 0, downloadRate: 0,
  freeleech: null, crossSeed: null, ratioCost: null, askedFor: null, replacementWithheld: null,
} as unknown as Download;

const OWED = {
  infoHash: ENTRY.infoHash, sourceTracker: "draupnirr", seedRule: "time_or_ratio", minimumSeedTimeSeconds: 259_200,
  minimumRatio: 1, requiredRatio: null, ruleShown: "same", observedRatio: null, accumulatedSeedTimeSeconds: 7_200,
  addedAt: 1_790_000_000, satisfiedAt: null, satisfiedBy: null, metEarlierAt: null, breachedAt: null,
  releasedAt: 1_790_100_000, releasedBy: "removedHere",
  crossSeedOf: { infoHash: "b".repeat(40), title: "Invented Show", media: null, tracker: "c411" },
} as unknown as Obligation;

const words = (obligation: Obligation | undefined) => codesOf(ENTRY, obligation, false).map((code) => code.word);

describe("a cross-seed owes nothing", () => {
  it("stands as nothing owed, whatever happened to its row", () => {
    expect([stateOf(OWED), standsOpen(OWED), outcomeOf(OWED)]).toEqual(["nothingOwed", false, null]);
  });

  it("wears one chip and no obligation word", () => {
    expect(words(OWED)).toContain(fr.screens.torrents.legendNothingOwed);
    expect(words(OWED)).not.toContain(fr.screens.torrents.obligationOpen);
    expect(words(OWED)).not.toContain(fr.screens.torrents.obligationDone);
  });

  it("says nothing is owed on its panel, and neither a seed time nor a ratio that frees", () => {
    const lines = factsOf(ENTRY, OWED);
    const said = (key: keyof typeof fr.screens.torrents.panel) =>
      lines.find((line) => line.c === fr.screens.torrents.panel[key])?.v;
    expect(said("obligation")).toBe(fr.screens.torrents.panel.obligationNothingOwed);
    expect([said("seedOwed"), said("ratioFrees"), said("deadline")]).toEqual([undefined, undefined, undefined]);
    expect(said("crossSeedOf")).toBe("Invented Show");
    expect(said("observed")).toContain("2");
  });

  it("is over for the filter and for RWK", () => {
    expect(torrentsInView([ENTRY], { tracker: "", obligation: "done" })).toEqual([ENTRY]);
    expect(owesNothing(ENTRY)).toBe(true);
  });
});
