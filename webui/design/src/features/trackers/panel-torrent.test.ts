// B-614: a torrent's panel says each fact once — its label, then its value, never the label again.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import "../../ui/panel";
import { producerFor, rendererFor } from "../../ui/panel/contract";
import { messageOf } from "./obligation-outcome";
import { factsOf } from "./panel-torrent";
import { ruleInWords } from "./rule-words";
import { settingInWords } from "../../lib/setting-words";
import { dayOf } from "./format";
import { codesOf, torrentItemMarkup } from "./torrent-card";
import type { Download } from "./queries";

const entries = DOWNLOADS as unknown as Download[];

describe("a torrent's facts", () => {
  it("never repeat their label in their value (« Ajouté le · Ajouté le 1er octobre »)", () => {
    // THE SEED DATES NO ENTRY; a published one is dated at its publication (L23), so one is dated here.
    const [entry] = entries;
    for (const one of [{ ...entry, addedAt: 1790812800 }, { ...entry, addedAt: null }]) {
      for (const line of factsOf(one, undefined)) {
        expect(line.v.toLowerCase().startsWith(line.c.toLowerCase()), `${line.c} · ${line.v}`).toBe(false);
      }
    }
  });
});

describe("a release name in the panel", () => {
  it("breaks after its dots, never inside a word, and no other fact is cut up", () => {
    const [entry] = entries;
    const lines = factsOf({ ...entry, name: "A.Show.S01.H264-GROUP" }, undefined);
    const markup = renderToStaticMarkup(createElement(() => rendererFor("faits")!({ type: "faits", lignes: lines })));

    expect(markup).toContain("A.<wbr/>Show.<wbr/>S01.<wbr/>H264-GROUP");
    expect(markup.match(/<wbr\/>/g)).toHaveLength(3);
  });
});

describe("what a torrent owes (row 836, L7)", () => {
  const [entry] = entries;
  // A running obligation: 72 h owed, a ratio of 1.1 frees it; the sweep read 0.84 and 31 h.
  const owed = {
    infoHash: "h", sourceTracker: "invented-tracker", title: null, dispatchedPath: null,
    minimumRatio: 1, requiredRatio: 1.1, minimumSeedTimeSeconds: 72 * 3600,
    observedRatio: 0.84, accumulatedSeedTimeSeconds: 31 * 3600, hitAndRunCount: null,
    addedAt: 1790812800, satisfiedAt: null, satisfiedBy: null, breachedAt: null, releasedAt: null,
    releasedBy: null, crossSeedOf: null, seedRule: "time_or_ratio", ruleShown: "same",
    writtenRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 },
    todayRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 }, metEarlierAt: null,
  } as Parameters<typeof factsOf>[1];
  /** The value of one fact, by its label's key. */
  const value = (lines: ReturnType<typeof factsOf>, key: string) =>
    lines.find((line) => line.c === i18next.t(`screens.torrents.panel.${key}`))?.v;

  it("states the seed time owed, the ratio that frees it, and what the torrent did", () => {
    const lines = factsOf({ ...entry, deadline: null }, owed);
    expect(value(lines, "seedOwed")).toBe(i18next.t("screens.torrents.panel.hours", { hours: "72" }));
    expect(value(lines, "ratioFrees")).toBe(
      i18next.t("screens.torrents.panel.ratioFreesValue", { ratio: "1,10", floor: "1,0", margin: "0,1" }),
    );
    expect(value(lines, "observed")).toBe([
      i18next.t("screens.torrents.panel.observedRatio", { ratio: "0,84" }),
      i18next.t("screens.torrents.panel.observedSeedTime", { hours: "31" }),
    ].join(" · "));
  });

  // ROW 907: a time-only or unknown rule is served no ratio that frees it — no line says one.
  it.each(["time_only", "unknown"] as const)("draws no ratio that frees a %s obligation", (seedRule) => {
    const lines = factsOf({ ...entry, deadline: null }, { ...owed!, seedRule, requiredRatio: null });
    expect(value(lines, "ratioFrees")).toBeUndefined();
    // ROW 1019: an unknown rule owes no duration — « Partage dû » says its rules are not written, never 72 h.
    expect(value(lines, "seedOwed")).toBe(seedRule === "unknown"
      ? i18next.t("screens.torrents.panel.obligationRulesUnwritten")
      : i18next.t("screens.torrents.panel.hours", { hours: "72" }));
  });

  it("says a met-by-ratio outcome with no ratio served, without breaking", () => {
    const met = { ...owed!, seedRule: "time_only" as const, requiredRatio: null, satisfiedAt: 1790900000, satisfiedBy: "ratio" as const };
    expect(messageOf(met)?.why).toBe(i18next.t("screens.torrents.outcome.ratioReached"));
  });

  it("says the torrent is not read yet when the sweep never saw it", () => {
    const lines = factsOf(entry, { ...owed!, observedRatio: null, accumulatedSeedTimeSeconds: null });
    expect(value(lines, "observed")).toBe(i18next.t("screens.torrents.panel.notObserved"));
  });

  it("says which arm met it", () => {
    const lines = factsOf(entry, { ...owed!, satisfiedAt: 1790900000, satisfiedBy: "seedTime" });
    expect(value(lines, "obligation")).toBe(i18next.t("screens.torrents.panel.obligationMetBy.seedTime", { date: dayOf(1790900000) }));
  });

  // ROW 960: a row is judged under the stricter of its written rule and today's; the panel says which.
  const loose = { seedRule: "time_or_ratio" as const, minimumRatio: 0, minimumSeedTimeSeconds: 72 * 3600 };
  const strict = { seedRule: "time_or_ratio" as const, minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 };

  it("says nothing of the rule where the written one and today's judge alike", () => {
    expect(value(factsOf(entry, owed), "ruleShown")).toBeUndefined();
  });

  it("says today's rule binds, stricter than the written one, in the one rule formatter", () => {
    const lines = factsOf(entry, { ...owed!, ruleShown: "today", writtenRule: loose, todayRule: strict });
    expect(value(lines, "ruleShown")).toBe(i18next.t("screens.torrents.panel.ruleShownToday", {
      rule: ruleInWords(strict), written: ruleInWords(loose),
    }));
    expect(ruleInWords(strict)).toBe(i18next.t("screens.torrents.panel.rule.time_or_ratio", {
      ratio: settingInWords("float", 1, 1), time: settingInWords("duration", 72 * 3600),
    }));
  });

  it("says the written rule binds when today's is looser, and both when each is stricter on one floor", () => {
    const written = factsOf(entry, { ...owed!, ruleShown: "written", writtenRule: strict, todayRule: loose });
    expect(value(written, "ruleShown")).toBe(i18next.t("screens.torrents.panel.ruleShownWritten", {
      rule: ruleInWords(strict), today: ruleInWords(loose),
    }));
    const longer = { ...loose, minimumSeedTimeSeconds: 96 * 3600 };
    const mixed = factsOf(entry, {
      ...owed!, minimumSeedTimeSeconds: 96 * 3600, ruleShown: "mixed", writtenRule: longer, todayRule: strict,
    });
    const binding = { ...strict, minimumSeedTimeSeconds: 96 * 3600 };
    expect(value(mixed, "ruleShown")).toBe(i18next.t("screens.torrents.panel.ruleShownMixed", {
      rule: ruleInWords(binding), written: ruleInWords(longer), today: ruleInWords(strict),
    }));
  });

  // The floor of « Ratio qui libère » is the BINDING rule's, never « the tracker's » when the written rule binds.
  it.each([
    ["today", loose, strict],
    ["written", strict, { ...strict, minimumRatio: 0.5 }],
    ["mixed", { ...loose, minimumSeedTimeSeconds: 96 * 3600 }, strict],
  ] as const)("names the rule applied, never the tracker, for the ratio that frees a %s-bound row", (ruleShown, writtenRule, todayRule) => {
    const lines = factsOf(entry, { ...owed!, ruleShown, writtenRule, todayRule });
    const said = value(lines, "ratioFrees");
    expect(said).toBe(i18next.t("screens.torrents.panel.ratioFreesValue", { ratio: "1,10", floor: "1,0", margin: "0,1" }));
    expect(said).not.toMatch(/tracker/i);
  });

  it("says a row stamped met under the written rule is running again, with that date", () => {
    const lines = factsOf(entry, { ...owed!, ruleShown: "today", writtenRule: loose, todayRule: strict, metEarlierAt: 1790900000 });
    expect(value(lines, "obligation")).toBe(
      i18next.t("screens.torrents.panel.obligationMetEarlier", { date: dayOf(1790900000) }),
    );
    expect(messageOf({ ...owed!, metEarlierAt: 1790900000 })).toBeNull();
  });

  it("says a row met only since today's rule bound it by the arm that holds, never the old date", () => {
    const lines = factsOf(entry, { ...owed!, ruleShown: "today", writtenRule: loose, todayRule: strict, satisfiedBy: "ratio" });
    expect(value(lines, "obligation")).toBe(i18next.t("screens.torrents.panel.obligationMetNowBy.ratio"));
  });

  it("never claims « none » for a torrent with no obligation row: both lines say the served state", () => {
    const lines = factsOf({ ...entry, deadline: null, deadlineState: "owedUndated" }, undefined);
    expect(value(lines, "obligation")).toBe(i18next.t("screens.torrents.panel.obligationUnrecorded"));
    expect(value(lines, "deadline")).toBe(i18next.t("screens.torrents.deadlineStates.owedUndated"));
    expect(value(lines, "seedOwed")).toBeUndefined();
  });
});

describe("a torrent card with no obligation row and no deadline (row 833)", () => {
  it("says what its deadline is as the server states it, never « aucune échéance »", () => {
    const [entry] = entries;
    const card = torrentItemMarkup(
      { ...entry, deadline: null, deadlineState: "rulesUnknown", crossSeed: null }, undefined, false, () => undefined,
    );
    expect(card).toContain(i18next.t("screens.torrents.deadlineStates.rulesUnknown"));
  });
});

// ROW 954: a dead download whose replacement the reswitch holds back says so, on its card and on its sheet.
describe("a download whose replacement is held back", () => {
  const [entry] = entries;
  const dead = {
    ...entry, state: "stalled" as const, progress: 0.3, addedAt: null, crossSeed: null,
    replacementWithheld: { reason: "all_stalled" as const, since: 1790812800, readAt: 1790899200 },
  };

  it("wears the chip on its card, and its legend says the same word", () => {
    expect(torrentItemMarkup(dead, undefined, false, () => undefined)).toContain('data-part="torrents/replacement-withheld"');
    expect(codesOf(dead, undefined, false).map((code) => code.word)).toContain(i18next.t("surfaces.withheld.chip"));
  });

  it("wears nothing when no pass holds it back, whether the server serves null or nothing", () => {
    for (const none of [null, undefined]) {
      const alive = { ...dead, replacementWithheld: none } as unknown as Download;
      expect(torrentItemMarkup(alive, undefined, false, () => undefined)).not.toContain("torrents/replacement-withheld");
      expect(codesOf(alive, undefined, false).map((code) => code.word)).not.toContain(i18next.t("surfaces.withheld.chip"));
    }
  });

  it("says since when and why, in two sentences above its facts", () => {
    const cache = { held: <Result>(key: readonly unknown[]) => (String(key[0]) === "/api/v1/acquisition/downloads"
      ? { downloads: [dead] } as Result : undefined) };
    const blocks = (producerFor("torrent")!(`${dead.infoHash}:${dead.tracker}`, cache)?.blocs ?? [])
      .filter((block): block is NonNullable<typeof block> => block !== null && block !== undefined);
    const notes = blocks.filter((block) => block.type === "note").map((block) => (block as { text: string }).text);
    expect(notes).toEqual([
      expect.stringMatching(/^Remplacement suspendu depuis le \d/),
      expect.stringMatching(/^Cause constatée le \d+\s\S+ : tous les téléchargements en cours sont bloqués/),
    ]);
    expect(blocks.findIndex((block) => block.type === "note")).toBeLessThan(blocks.findIndex((block) => block.type === "faits"));
  });
});

// Acquisition said « Ce n'est pas le film demandé » of a release of another film, and its torrent said nothing.
describe("a torrent that is not the film asked for", () => {
  const seeded = { ...entries[0], crossSeed: null };
  const said = i18next.t("screens.torrents.notAsked", { asked: "Avatar 5" });
  const panelOf = (entry: Download) => producerFor("torrent")!(`${entry.infoHash}:${entry.tracker ?? ""}`, {
    held: (key: readonly unknown[]) => (String(key[0]).endsWith("downloads") ? { downloads: [entry] } : { items: [] }),
  } as never);

  it("is said so by its card and by its panel", () => {
    const entry = { ...seeded, kind: "movie", title: "Avatar (2009)", askedFor: "Avatar 5" } as Download;
    expect(torrentItemMarkup(entry, undefined, false, () => undefined)).toContain('data-part="torrents/not-asked"');
    expect(panelOf(entry)?.blocs).toContainEqual({ type: "note", text: said });
  });

  it("names a show as a show", () => {
    const entry = { ...seeded, kind: "season", season: 2, title: "Harbour Lights", askedFor: "Autumn Quarry" } as Download;
    const words = i18next.t("screens.torrents.notAskedShow", { asked: "Autumn Quarry" });
    expect(panelOf(entry)?.blocs).toContainEqual({ type: "note", text: words });
  });

  it("is said of no other", () => {
    for (const askedFor of [undefined, null]) {
      const entry = { ...seeded, askedFor };
      expect(torrentItemMarkup(entry, undefined, false, () => undefined)).not.toContain("torrents/not-asked");
      expect(JSON.stringify(panelOf(entry))).not.toContain(said);
    }
  });
});
